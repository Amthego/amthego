#!/usr/bin/env python3
"""
test_replay_cross_language.py -- l'usage unique partage entre langues
(2026-12-22).

Les gardes TypeScript, Go et Java partagent un repertoire
(`AMTHE_REPLAY_DIR`) : un fichier par etape, nomme par le sha256 de
`agent` saut de ligne `request_id`, et un fichier `clock` (l'heure la plus
recente acceptee). Les gardes Python et Rust partagent une base SQLite
(`AMTHE_REPLAY_DB`). Jusqu'ici ce partage etait vrai par construction, sans
test : ici chaque garde est un vrai processus de sa langue
(`tests/cross_replay/`), et ils se disputent les memes jetons.

Chaque langue absente (node et sdk/typescript/dist, go, javac et
sdk/java/target/classes, cargo) saute ses cas.
"""
import dataclasses
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SDK = Path(__file__).resolve().parent
REPO = SDK.parent.parent
CROSS = REPO / "tests" / "cross_replay"
sys.path.insert(0, str(SDK))
from amthe_guard import AuthorizationToken  # noqa: E402

KEY = Ed25519PrivateKey.from_private_bytes(bytes.fromhex("22" * 32))
PUB = KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("AMTHE_", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS"))}


def token(rid, issued, life=60):
    t = AuthorizationToken(agent="bot", action="refund_order", request_id=rid, issued_at=issued,
                           expires_at=issued + life, audit_hash="sha256:" + "ab" * 32, signature="", amount="80")
    t = dataclasses.replace(t, signature=KEY.sign(t.message()).hex())
    return {k: v for k, v in dataclasses.asdict(t).items() if v is not None}


@pytest.fixture(scope="module")
def guards(tmp_path_factory):
    """Commande de chaque garde disponible, par langue."""
    out = tmp_path_factory.mktemp("cross_bin")
    cmds = {"python": [sys.executable, str(CROSS / "guard.py")]}
    if shutil.which("node") and (REPO / "sdk/typescript/dist/src/index.js").exists():
        cmds["ts"] = ["node", str(CROSS / "guard.mjs")]
    if shutil.which("go"):
        subprocess.run(["go", "build", "-o", str(out / "guard_go"), "."], cwd=CROSS / "go", check=True, env=ENV)
        cmds["go"] = [str(out / "guard_go")]
    classes = REPO / "sdk/java/target/classes"
    if shutil.which("javac") and (classes / "amthe/Guard.class").exists():
        subprocess.run(["javac", "-d", str(out), "-cp", str(classes), str(CROSS / "java/CrossGuard.java")],
                       check=True, env=ENV, capture_output=True)
        cmds["java"] = ["java", "-cp", f"{classes}{os.pathsep}{out}", "CrossGuard"]
    if shutil.which("cargo"):
        r = subprocess.run(["cargo", "build", "-q", "--manifest-path", str(CROSS / "rust/Cargo.toml")],
                           env={**ENV, "CARGO_TARGET_DIR": str(REPO / "target")}, capture_output=True)
        if r.returncode == 0:
            cmds["rust"] = [str(REPO / "target/debug/crossreplay")]
    return cmds


# AMTHE_CROSS_STRICT=1 (la CI) : une langue absente fait echouer, au lieu de sauter.
STRICT = os.environ.get("AMTHE_CROSS_STRICT") == "1"


def _skip(why):
    if STRICT:
        pytest.fail(f"AMTHE_CROSS_STRICT=1 : {why}")
    pytest.skip(why)


def run(guards, lang, store, now, tok, op="run"):
    if lang not in guards:
        _skip(f"garde {lang} indisponible ici")
    req = json.dumps({"store": str(store), "now": now, "server_key": PUB, "token": tok, "op": op})
    r = subprocess.run(guards[lang] + [req], capture_output=True, text=True, env=ENV, timeout=120)
    assert r.returncode == 0, (lang, r.stderr)
    return r.stdout.strip().splitlines()[-1]


DIR_LANGS = ["ts", "go", "java"]
DB_LANGS = ["python", "rust"]


@pytest.mark.parametrize("langs,kind", [(DIR_LANGS, "dir"), (DB_LANGS, "db")])
def test_a_token_run_in_one_language_is_refused_in_the_others(guards, tmp_path, langs, kind):
    store = tmp_path / ("replay" if kind == "dir" else "replay.db")
    for i, first in enumerate(langs):
        tok = token(f"r{i}", 1000)
        assert run(guards, first, store, 1010, tok) == "ok"
        for other in langs:
            assert run(guards, other, store, 1010, tok) == "already_used", (first, other)


def test_the_step_file_has_the_same_name_and_content_in_every_language(guards, tmp_path):
    import hashlib
    for lang in DIR_LANGS:
        store = tmp_path / lang
        assert run(guards, lang, store, 1010, token("r1", 1000)) == "ok"
        name = hashlib.sha256(b"bot\nr1").hexdigest()
        assert (store / name).read_text().strip() == str(1010 + 86400), lang
        assert (store / "clock").read_text().strip() == "1010", lang


@pytest.mark.parametrize("langs,kind", [(DIR_LANGS, "dir"), (DB_LANGS, "db")])
def test_guards_of_every_language_racing_for_one_token_run_it_once(guards, tmp_path, langs, kind):
    store = tmp_path / ("replay" if kind == "dir" else "replay.db")
    present = [lang for lang in langs if lang in guards]
    if len(present) < len(langs):
        _skip(f"langues absentes : {sorted(set(langs) - set(present))}")
    tok = token("race", 1000)
    jobs = present * 4
    with ThreadPoolExecutor(len(jobs)) as pool:
        results = list(pool.map(lambda lang: run(guards, lang, store, 1010, tok), jobs))
    assert sorted(results) == ["already_used"] * (len(jobs) - 1) + ["ok"], results


def test_a_reissued_token_for_a_run_step_is_refused_across_languages_until_forgotten(guards, tmp_path):
    store = tmp_path / "replay"
    assert run(guards, "java", store, 1010, token("step", 1000)) == "ok"
    reissued = token("step", 1100)  # same request_id, new times: the step memory holds
    assert run(guards, "ts", store, 1110, reissued) == "already_used"
    assert run(guards, "go", store, 1110, reissued) == "already_used"
    assert run(guards, "ts", store, 1110, reissued, op="forget") == "forgotten"
    assert run(guards, "go", store, 1110, reissued) == "ok"


@pytest.mark.parametrize("langs,kind", [(DIR_LANGS, "dir"), (DB_LANGS, "db")])
def test_a_clock_sent_back_after_a_later_run_is_refused_across_languages(guards, tmp_path, langs, kind):
    store = tmp_path / ("replay" if kind == "dir" else "replay.db")
    far = 1010 + 2 * 86400
    first, rest = langs[0], langs[1:]
    assert run(guards, first, store, far, token("future", far - 10)) == "ok"
    for other in rest:
        assert run(guards, other, store, 1020, token(f"back_{other}", 1000)) == "clock_went_back", other


def test_an_unreadable_clock_file_closes_every_directory_guard(guards, tmp_path):
    store = tmp_path / "replay"
    store.mkdir()
    (store / "clock").write_text("not a time")
    for lang in DIR_LANGS:
        assert run(guards, lang, store, 1010, token(f"c_{lang}", 1000)) == "replay_store_unavailable", lang
