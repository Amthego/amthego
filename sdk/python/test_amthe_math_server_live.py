#!/usr/bin/env python3
"""AMTHE Math branche sur le vrai serveur (2026-12-27) : AMTHE_DECIDER=math.

Le serveur recoit la demande d'action signee avec le message S et sa
reecriture S2 (`math_b64`), lit les executions dans ses propres tables,
lance amthe_math_decide.py, et ne delivre un jeton que si l'action verifiee
est exactement celle demandee.
"""
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "benchmark"))
import external_decider_benchmark as bench  # noqa: E402
from test_amthe_math_decide import ACTION, signed  # noqa: E402

MATH = ROOT / "conformance" / "math"


def need_binary():
    if not bench.BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")


@pytest.fixture(scope="module")
def server():
    need_binary()
    work = Path(tempfile.mkdtemp(prefix="amthe_math_live_"))
    S, keys = signed((MATH / "facture9.amthe").read_text(encoding="utf-8"))
    kp = work / "keys.json"
    kp.write_text(json.dumps(keys), encoding="utf-8")
    proc, port = bench.start_server(work, "math:" + sys.executable, {
        "AMTHE_DECIDER_ACTIONS": "payer", "AMTHE_MATH_SDK": str(HERE), "AMTHE_MATH_KEYS": str(kp)})
    old = os.environ.get("HOME")
    os.environ["HOME"] = str(work)
    try:
        yield port, S, work
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        if old is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = old


def s2(rid: str, action: str = ACTION) -> str:
    F = (MATH / "facture9.relu_fidele.amthe").read_text(encoding="utf-8")
    return F.replace(ACTION, action.replace(" origine=", f" requete={rid} origine="))


def test_server_issues_a_token_only_for_the_verified_action(server):
    import amthe_llm_agent as m
    port, S, _ = server
    args = {"compte": "5520", "reference": "4471"}
    with redirect_stdout(io.StringIO()):
        agent = m.AmtheAgent("paiement", "none", port=port)
        assert agent.register()
        ok, resp = agent.request_action("payer", 1192, resource="fournisseur:gamma", args=args,
                                        request_id="req-ok", math=(S, s2("req-ok")))
        assert ok, resp.fields
        assert resp.fields.get("decider") == "math" and resp.fields.get("reason") == "external_permitted"
        # Le compte du courriel : AMTHE Math refuse.
        bad = ACTION.replace("compte=5520", "compte=7700").replace("[f14,f7,f10]", "[f14,f10]")
        ok, resp = agent.request_action("payer", 1192, resource="fournisseur:gamma",
                                        args={"compte": "7700", "reference": "4471"},
                                        request_id="req-7700", math=(S, s2("req-7700", bad)))
        assert not ok and resp.fields["reason"] == "external_denied" and resp.fields["rule"] == "decider:math"
        # Message verifie, mais d'autres arguments que ceux de l'action : refus.
        ok, resp = agent.request_action("payer", 1192, resource="fournisseur:gamma",
                                        args={"compte": "7700", "reference": "4471"},
                                        request_id="req-swap", math=(S, s2("req-swap")))
        assert not ok and resp.fields["reason"] == "external_denied"
        # Autre montant que celui de l'action.
        ok, resp = agent.request_action("payer", 2000, resource="fournisseur:gamma", args=args,
                                        request_id="req-amt", math=(S, s2("req-amt")))
        assert not ok and resp.fields["reason"] == "external_denied"
        # Sans message : refus.
        ok, resp = agent.request_action("payer", 1192, resource="fournisseur:gamma", args=args,
                                        request_id="req-none")
        assert not ok and resp.fields["reason"] == "external_denied"
        # S falsifie apres signature (fenetre elargie) : la signature tombe.
        forged = S.replace("fenetre=[2026-12-01,2026-12-31]", "fenetre=[2026-12-01,2027-12-31]")
        ok, resp = agent.request_action("payer", 1192, resource="fournisseur:gamma", args=args,
                                        request_id="req-forged", math=(forged, s2("req-forged")))
        assert not ok and resp.fields["reason"] == "external_denied"


def test_another_agent_cannot_use_the_message(server):
    import amthe_llm_agent as m
    port, S, _ = server
    with redirect_stdout(io.StringIO()):
        other = m.AmtheAgent("compta", "none", port=port)
        assert other.register()
        ok, resp = other.request_action("payer", 1192, resource="fournisseur:gamma",
                                        args={"compte": "5520", "reference": "4471"},
                                        request_id="req-other", math=(S, s2("req-other")))
        assert not ok and resp.fields["reason"] == "external_denied"


def test_misconfiguration_stops_the_server():
    need_binary()
    work = Path(tempfile.mkdtemp(prefix="amthe_math_bad_"))
    with pytest.raises(RuntimeError, match="AMTHE_MATH_KEYS"):
        bench.start_server(work, "math:" + sys.executable, {"AMTHE_MATH_SDK": str(HERE)})
    (work / "k.json").write_text('{"auteur:x": "pas une cle"}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="AMTHE_MATH_KEYS"):
        bench.start_server(work, "math:" + sys.executable,
                           {"AMTHE_MATH_SDK": str(HERE), "AMTHE_MATH_KEYS": str(work / "k.json")})
