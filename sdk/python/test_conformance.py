#!/usr/bin/env python3
"""
test_conformance.py -- AMTHE controle v1 (2026-11-25).

1. Le SDK Python donne exactement les vecteurs de conformance/vectors.json
   (octets canoniques, signatures, message et verdicts des jetons).
2. Le testeur boite noire (conformance/run_server_conformance.py), ecrit
   d'apres la specification seule, passe 13/13 contre le vrai serveur.
   Saute si target/debug/amthe_parser n'est pas compile.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
REPO = SDK.parent.parent
BINARY = REPO / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))
import amthe_signing  # noqa: E402
from amthe_guard import AuthorizationToken, AmtheGuard, Unauthorized  # noqa: E402

V = json.loads((REPO / "conformance" / "vectors.json").read_text())


def test_sdk_signing_matches_vectors():
    for case in V["signing"]:
        msg = case["message"]
        assert amthe_signing.signing_bytes(msg).decode() == case["canonical"], case["name"]
        assert amthe_signing.sign_intent(msg, V["agent_private_key"]) == msg["intent"]["signature"], case["name"]


def test_sdk_guard_matches_token_verdicts():
    t = V["token"]
    base = AuthorizationToken(signature=t["signature"], **t["fields"])
    assert base.message().decode() == t["message"]
    for c in t["verdicts"]:
        tok = AuthorizationToken(**{**base.__dict__, **c.get("token", {})})
        guard = AmtheGuard(t["server_public_key"], skew=t["skew"], clock=lambda c=c: c["now"], require_proof=False, require_args=False)
        try:
            guard.check(tok, c["action"], c["agent"], c["amount"])
            got = "ok"
        except Unauthorized as e:
            got = e.reason
        assert got == c["expect"], c["case"]


def test_max_age_refuses_an_old_token_before_its_expiry(monkeypatch):
    t = V["token"]
    tok = AuthorizationToken(signature=t["signature"], **t["fields"])  # issued_at 1000, expires_at 1060

    def verdict(now, **kw):
        g = AmtheGuard(t["server_public_key"], skew=0, clock=lambda: now, require_proof=False, require_args=False, **kw)
        try:
            g.check(tok, "refund_order", "bot", "80")
            return "ok"
        except Unauthorized as e:
            return e.reason

    assert verdict(1010) == "ok"
    assert verdict(1004, max_age=5) == "ok"
    assert verdict(1010, max_age=5) == "expired"
    assert verdict(1010, max_age=0) == "ok"
    with pytest.raises(ValueError):
        AmtheGuard(t["server_public_key"], max_age=-1)
    monkeypatch.setenv("AMTHE_TOKEN_MAX_AGE_SECS", "5")
    assert verdict(1010) == "expired"
    monkeypatch.setenv("AMTHE_TOKEN_MAX_AGE_SECS", "abc")
    with pytest.raises(ValueError):
        AmtheGuard(t["server_public_key"])


def test_black_box_runner_passes_against_the_server(tmp_path):
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    env = {**os.environ, "AMTHE_PORT": "6060", "AMTHE_REST_PORT": "9090", "AMTHE_KB_VERIFY": "off"}
    for k in ("AMTHE_DEV_MODE", "AMTHE_POLICY_AUTHORS"):
        env.pop(k, None)
    proc = subprocess.Popen([str(BINARY)], cwd=tmp_path, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                socket.create_connection(("127.0.0.1", 6060), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.25)
        r = subprocess.run([sys.executable, "-I", str(REPO / "conformance" / "run_server_conformance.py"),
                            "--port", "6060", "--server-key", str(tmp_path / "amthe_adn.db.server_key.pub")],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "23/23 conformes" in r.stdout
    finally:
        proc.terminate()
        proc.wait(timeout=10)


# -- Liaison, corps d'arguments et montants (2026-12-22, red team) ------------
from amthe_guard import strict_json_loads, args_sha256, _decimal, ArgsError  # noqa: E402


def binding_verdict(case, keys=None):
    b = V["binding"]
    t = b[case["token"]]
    tok = AuthorizationToken(signature=t["signature"], **t["fields"])
    assert tok.message().decode() == t["message"]
    guard = AmtheGuard(keys or V["token"]["server_public_key"], skew=0, clock=lambda: 1010,
                       require_proof=case["require_proof"], require_args=case["require_args"])
    args = None if case["args"] is None else strict_json_loads(case["args"])
    try:
        guard.check(tok, "refund_order", "bot", "80", case["proof"], case["body"].encode(), call_args=args)
        return "ok"
    except Unauthorized as e:
        return e.reason


def test_binding_vectors():
    b = V["binding"]
    tok = AuthorizationToken(signature="", **b["bound"]["fields"])
    from amthe_guard import proof_message
    assert proof_message(tok, b"{\"amount\":80,\"order_id\":42}").decode() == b["proof_message"]
    for c in b["cases"]:
        assert binding_verdict(c) == c["expect"], c["case"]


def test_server_keys_vectors():
    for k in V["server_keys"]["cases"]:
        if k["expect"] == "bad_key":
            with pytest.raises(ValueError):
                AmtheGuard(k["keys"])
            continue
        for c in V["binding"]["cases"]:
            want = c["expect"] if k["expect"] == "same" else "bad_signature"
            assert binding_verdict(c, k["keys"]) == want, (k["case"], c["case"])


def test_args_vectors():
    for v in V["args"]:
        try:
            got = args_sha256(strict_json_loads(v["body"]))
        except (ValueError, ArgsError):
            got = None
        assert got == v["sha256"], v["body"][:80]


def test_amount_vectors():
    for v in V["amounts"]:
        x, y = _decimal(v["a"]), _decimal(v["b"])
        assert (x is not None and y is not None and x == y) == v["equal"], v
