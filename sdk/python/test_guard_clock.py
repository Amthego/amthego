#!/usr/bin/env python3
"""
test_guard_clock.py -- le garde face a une horloge manipulee (2026-12-22,
menace T6 de docs/THREAT_MODEL.md).

Ce qui tient :
- horloge en avance : un jeton encore valide est refuse (`expired`), ferme ;
- horloge en retard : un jeton emis dans le futur est refuse
  (`not_yet_valid`) au-dela de `skew` ;
- un jeton deja execute reste refuse quand l'horloge recule ;
- (corrige ce jour) apres un saut en avant ou le garde a accepte un jeton,
  une horloge revenue en arriere est refusee (`clock_went_back`). Avant, le
  menage de la memoire, fait a l'heure avancee, oubliait les jetons deja
  executes, qui repassaient au retour de l'horloge ;
- (corrige ce jour) un rejeu refuse ne bloque plus la base SQLite partagee.

Limite, testee pour rester visible : un garde hors ligne neuf, sans
memoire, dont l'horloge recule, accepte un jeton expire jamais utilise. Le
garde en ligne le refuse : le serveur juge avec sa propre horloge.
"""
import dataclasses
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SDK = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK))
from amthe_guard import AmtheGuard, AuthorizationToken, Unauthorized  # noqa: E402

KEY = Ed25519PrivateKey.from_private_bytes(bytes.fromhex("22" * 32))
PUB = KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
DAY = 86400


def token(rid, issued, life=60):
    t = AuthorizationToken(agent="bot", action="refund_order", request_id=rid, issued_at=issued,
                           expires_at=issued + life, audit_hash="sha256:" + "ab" * 32, signature="", amount="80")
    return dataclasses.replace(t, signature=KEY.sign(t.message()).hex())


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


_OPEN: list = []


@pytest.fixture(autouse=True)
def _close_guards():
    """Chaque garde cree par un test est ferme apres lui (base anti-rejeu)."""
    yield
    while _OPEN:
        _OPEN.pop().close()


def guard(clock, **kw):
    g = AmtheGuard(PUB, clock=clock, skew=5, require_proof=False, require_args=False, **kw)
    _OPEN.append(g)
    return g


def verdict(g, t):
    try:
        g.run(t, "refund_order", lambda: None, agent="bot", amount="80")
        return "ok"
    except Unauthorized as e:
        return e.reason


def test_a_clock_ahead_refuses_a_valid_token():
    c = Clock(1000 + 60 + 6)
    assert verdict(guard(c), token("r1", 1000)) == "expired"


def test_a_clock_behind_refuses_a_token_from_the_future_beyond_skew():
    c = Clock(1000 - 6)
    assert verdict(guard(c), token("r1", 1000)) == "not_yet_valid"
    c.now = 1000 - 5
    assert verdict(guard(c), token("r1", 1000)) == "ok"


def test_a_run_token_stays_refused_when_the_clock_goes_back():
    c = Clock(1050)
    g = guard(c)
    assert verdict(g, token("r1", 1000)) == "ok"
    c.now = 1046  # within skew: a normal clock correction
    assert verdict(g, token("r1", 1000)) == "already_used"
    assert verdict(g, token("r2", 1000)) == "ok"


@pytest.mark.parametrize("durable", [False, True])
def test_pruning_after_a_jump_forward_does_not_reopen_a_run_token(durable, tmp_path):
    # The server and the guard both jump two days ahead (the server signs a
    # token B there), then come back. Before: B's run pruned A from the
    # memory, and A ran a second time on return.
    c = Clock(1010)
    kw = {"replay_db": str(tmp_path / "replay.db")} if durable else {}
    g = guard(c, **kw)
    assert verdict(g, token("A", 1000)) == "ok"
    far = 1010 + 2 * DAY
    c.now = far
    assert verdict(g, token("B", far - 10)) == "ok"
    c.now = 1020
    # this guard still holds A in its own memory (pruned past 10,000 entries)
    assert verdict(g, token("A", 1000)) in ("already_used", "clock_went_back")
    assert verdict(g, token("D", 1000)) == "clock_went_back"
    if durable:
        # another process on the same file, with the right clock: refused too
        assert verdict(guard(Clock(1020), **kw), token("A", 1000)) == "clock_went_back"


def test_rewinding_to_run_an_old_unused_token_is_refused_after_a_later_run(tmp_path):
    db = str(tmp_path / "replay.db")
    c = Clock(5000)
    assert verdict(guard(c, replay_db=db), token("now", 4990)) == "ok"
    old = token("captured", 1000)  # expired, never run
    c.now = 1010
    assert verdict(guard(c, replay_db=db), old) == "clock_went_back"


class Jumpy:
    """Une horloge qui saute a chaque lecture, dans l'ordre donne, puis reste :
    l'heure change ENTRE la verification du jeton et son inscription."""

    def __init__(self, *times):
        self.times = list(times)

    def __call__(self):
        return self.times.pop(0) if len(self.times) > 1 else self.times[0]


@pytest.mark.parametrize("durable", [False, True])
@pytest.mark.parametrize("jumps", [(1010, 1010 - 2 * 86400), (1010, 1010 + 2 * 86400), (1010, 900, 1010)])
def test_a_clock_that_moves_during_a_run_never_runs_a_token_twice(durable, jumps, tmp_path):
    # 2026-12-22 : l'horloge saute (deux jours en arriere, en avant, ou fait
    # un aller-retour) pendant un `run`, entre la verification et
    # l'inscription. Quel que soit le verdict de ce run, le jeton ne
    # s'execute jamais deux fois, ni dans ce garde ni dans un autre.
    db = str(tmp_path / "replay.db") if durable else None
    runs = []
    g = guard(Jumpy(*jumps), replay_db=db)
    t = token("move", 1000)

    def once(gd):
        try:
            gd.run(t, "refund_order", lambda: runs.append(1), agent="bot", amount="80")
        except Unauthorized:
            pass
    for _ in range(3):
        once(g)
    if durable:
        for _ in range(3):
            once(guard(Clock(1010), replay_db=db))
    assert len(runs) <= 1


def test_without_memory_a_rewound_offline_guard_accepts_an_expired_unused_token():
    # Known limit, kept visible: nothing in a fresh offline guard knows the
    # real time. AMTHE_REPLAY_DB (which remembers the latest time) or the
    # online guard (the server's clock) close it.
    assert verdict(guard(Clock(1010)), token("captured", 1000)) == "ok"


def test_a_refused_replay_does_not_lock_the_shared_database(tmp_path):
    # Before: the refusal left the DELETE's write transaction open; every
    # other guard on the file waited 5 s, then crashed (database is locked).
    db = str(tmp_path / "replay.db")
    g1, g2 = guard(Clock(1010), replay_db=db), guard(Clock(1010), replay_db=db)
    assert verdict(g1, token("A", 1000)) == "ok"
    assert verdict(g2, token("A", 1000)) == "already_used"
    t0 = time.monotonic()
    assert verdict(g1, token("C", 1000)) == "ok"
    assert time.monotonic() - t0 < 1


def test_concurrent_guards_on_one_file_keep_one_run_and_the_clock(tmp_path):
    db = str(tmp_path / "replay.db")
    results = []
    guards = [guard(Clock(1010), replay_db=db) for _ in range(8)]
    threads = [threading.Thread(target=lambda g=g: results.append(verdict(g, token("A", 1000)))) for g in guards]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["already_used"] * 7 + ["ok"]


# -- Garde en ligne : le serveur juge avec sa propre horloge --------------------
BINARY = SDK.parent.parent / "target" / "debug" / "amthe_parser"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    workdir = Path(tempfile.mkdtemp(prefix="amthe_clock_"))
    port, rest = free_port(), free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("AMTHE_")}
    env.update({"AMTHE_PORT": str(port), "AMTHE_REST_PORT": str(rest), "AMTHE_KB_VERIFY": "off",
                "AMTHE_AUTHZ_TTL_SECS": "2"})
    proc = subprocess.Popen([str(BINARY)], cwd=workdir, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(240):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    else:
        proc.terminate()
        pytest.fail("serveur injoignable")
    yield workdir, port
    proc.terminate()
    proc.wait(timeout=15)


def test_the_online_guard_refuses_an_expired_token_whatever_its_own_clock(server, monkeypatch, tmp_path):
    import amthe_llm_agent as m
    workdir, port = server
    monkeypatch.setenv("HOME", str(tmp_path))
    bot = m.AmtheAgent(f"bot_{uuid.uuid4().hex[:10]}", "none", port=port)
    assert bot.register()
    tok = bot.authorize("export_report")
    assert tok is not None
    key = (workdir / "amthe_adn.db.server_key.pub").read_text().strip()
    time.sleep(tok.expires_at - time.time() + 7)  # expired for real, beyond skew
    rewound = lambda: tok.issued_at + 1  # noqa: E731
    offline = AmtheGuard(key, clock=rewound, require_proof=False, require_args=False)
    offline.check(tok, "export_report")  # the known limit: its clock says valid
    online = AmtheGuard(key, clock=rewound, online=("127.0.0.1", port), require_proof=False, require_args=False)
    with pytest.raises(Unauthorized) as e:
        online.run(tok, "export_report", lambda: None)
    assert e.value.reason == "expired"
