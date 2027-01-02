#!/usr/bin/env python3
"""
test_retry_idempotency_live.py -- un nouvel essai de la MEME etape ne fait
pas l'action deux fois, sur le vrai serveur (2026-12-15).

Question posee sur r/mcp : un jeton a usage unique est consomme quand l'appel
part. Si la reponse se perd, l'agent reessaie et obtient un second jeton pour
la meme action ; chaque decision est juste prise seule, mais l'action a lieu
deux fois. L'etape, c'est le `request_id` (le numero de facture, pas un
identifiant tire au hasard). Avant ce correctif, le serveur redonnait un jeton
pour le meme request_id tant qu'aucun recu ne disait `ok` ou `unknown`, et le
garde oubliait l'etape a l'expiration du jeton.

Maintenant :
- jeton precedent UTILISE (garde en ligne) sans recu : `execution_unconfirmed`,
  jusqu'au recu de l'executant (`failed` permet de reessayer) ;
- jeton precedent encore valable : `token_outstanding`, avec `retry_after` ;
- jeton precedent expire sans usage connu : nouveau jeton (l'ancien ne vaut
  plus rien) ; le garde, lui, se souvient de l'etape 24 h (`step_memory`).
Saute si target/debug/amthe_parser n'est pas compile.
"""
import io
import sys
import time
import uuid
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_competitor_gaps_live import start  # noqa: E402

TTL, GRACE = 2, 5


@pytest.fixture(scope="module")
def server():
    proc, work, port = start({"AMTHE_EXECUTORS": "gate_*", "AMTHE_AUTHZ_TTL_SECS": str(TTL),
                              "AMTHE_STEP_GRACE_SECS": str(GRACE)})
    yield work, port
    proc.terminate()
    proc.wait(timeout=15)


@pytest.fixture
def env(server, monkeypatch):
    work, port = server
    monkeypatch.setenv("HOME", str(work))
    import amthe_llm_agent as m
    key = (work / "amthe_adn.db.server_key.pub").read_text().strip()

    def make(prefix):
        with redirect_stdout(io.StringIO()):
            a = m.AmtheAgent(f"{prefix}_{uuid.uuid4().hex[:8]}", "none", port=port)
            assert a.register()
        return a
    owner = make("owner")

    def bot_allowed(action):
        bot = make("bot")
        with redirect_stdout(io.StringIO()):
            owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": action, "modality": "MAY"}])
        return bot
    return m, key, make, bot_allowed, port


def guard(key, **kw):
    from amthe_guard import AmtheGuard
    return AmtheGuard(key, require_proof=False, require_args=False, **kw)


def wait_past(token):
    time.sleep(max(0.0, token.expires_at + GRACE + 1.5 - time.time()))


def test_online_guard_lost_response_gets_no_second_token(env):
    """Le jeton est consomme aupres du serveur, l'action a lieu, la reponse se
    perd : le nouvel essai n'obtient rien tant que l'executant n'a pas rendu
    compte. Un recu `failed` rouvre l'etape."""
    m, key, make, bot_allowed, port = env
    bot, gate = bot_allowed("pay_invoice"), make("gate")
    paid = []
    with redirect_stdout(io.StringIO()):
        t1 = bot.authorize("pay_invoice", amount=499, request_id="INV-1182")
        guard(key, online=("127.0.0.1", port)).run(t1, "pay_invoice", lambda: paid.append(499), amount=499)
        # ... la reponse ne revient pas a l'agent, qui reessaie la meme facture.
        with pytest.raises(m.ActionDenied) as e:
            bot.authorize("pay_invoice", amount=499, request_id="INV-1182")
        assert e.value.reason == "execution_unconfirmed" and e.value.rule == "idempotency"
        assert e.value.fields["pending_audit_hash"] == t1.audit_hash
        # Meme apres l'expiration du jeton : l'action a peut-etre eu lieu.
        wait_past(t1)
        with pytest.raises(m.ActionDenied, match="execution_unconfirmed"):
            bot.authorize("pay_invoice", amount=499, request_id="INV-1182")
        # Une autre facture passe.
        assert bot.authorize("pay_invoice", amount=10, request_id="INV-1183")
        # L'executant dit que le paiement a echoue : on peut reessayer.
        gate.report_execution(t1, "failed", detail="bank_timeout_no_debit")
        t2 = bot.authorize("pay_invoice", amount=499, request_id="INV-1182")
    assert t2.audit_hash != t1.audit_hash
    assert paid == [499]


def test_online_guard_ok_receipt_closes_the_step_for_good(env):
    m, key, make, bot_allowed, port = env
    bot, gate = bot_allowed("pay_invoice"), make("gate")
    with redirect_stdout(io.StringIO()):
        t1 = bot.authorize("pay_invoice", amount=80, request_id="INV-2")
        guard(key, online=("127.0.0.1", port)).run(t1, "pay_invoice", lambda: None, amount=80)
        gate.report_execution(t1, "ok")
        with pytest.raises(m.ActionDenied, match="already_executed"):
            bot.authorize("pay_invoice", amount=80, request_id="INV-2")


def test_offline_guard_retry_is_refused_twice_over(env):
    """Garde hors ligne : le serveur ne sait pas que le jeton a servi.
    Avant l'expiration, le serveur refuse un second jeton ; apres, il en
    donne un, mais le garde se souvient de l'etape et refuse de l'executer."""
    m, key, make, bot_allowed, port = env
    from amthe_guard import Unauthorized
    bot = bot_allowed("pay_invoice")
    g = guard(key)
    paid = []
    with redirect_stdout(io.StringIO()):
        t1 = bot.authorize("pay_invoice", amount=499, request_id="INV-7")
        g.run(t1, "pay_invoice", lambda: paid.append(1), amount=499)
        with pytest.raises(m.ActionDenied) as e:
            bot.authorize("pay_invoice", amount=499, request_id="INV-7")
        assert e.value.reason == "token_outstanding"
        assert int(e.value.fields["retry_after"]) > t1.expires_at
        wait_past(t1)
        t2 = bot.authorize("pay_invoice", amount=499, request_id="INV-7")
    with pytest.raises(Unauthorized) as e:
        g.run(t2, "pay_invoice", lambda: paid.append(2), amount=499)
    assert e.value.reason == "already_used"
    assert paid == [1]
    # On SAIT que l'action n'a pas eu lieu : le garde peut l'oublier.
    g.forget(bot.name, "INV-7")
    with redirect_stdout(io.StringIO()):
        wait_past(t2)
        t3 = bot.authorize("pay_invoice", amount=499, request_id="INV-7")
    g.run(t3, "pay_invoice", lambda: paid.append(3), amount=499)
    assert paid == [1, 3]


def test_offline_guard_remembers_the_step_across_a_restart(env, tmp_path):
    m, key, make, bot_allowed, port = env
    from amthe_guard import Unauthorized
    bot = bot_allowed("pay_invoice")
    db = str(tmp_path / "replay.db")
    with redirect_stdout(io.StringIO()):
        t1 = bot.authorize("pay_invoice", amount=5, request_id="INV-9")
        guard(key, replay_db=db).run(t1, "pay_invoice", lambda: None, amount=5)
        wait_past(t1)
        t2 = bot.authorize("pay_invoice", amount=5, request_id="INV-9")
    with pytest.raises(Unauthorized, match="already_used"):
        guard(key, replay_db=db).run(t2, "pay_invoice", lambda: None, amount=5)


def test_a_token_that_never_arrived_can_be_asked_again(env):
    """La reponse d'autorisation se perd : le jeton n'a jamais servi. Une fois
    expire, l'agent en obtient un autre pour la meme etape, et l'action a
    lieu une fois."""
    m, key, make, bot_allowed, port = env
    bot = bot_allowed("pay_invoice")
    paid = []
    with redirect_stdout(io.StringIO()):
        lost = bot.authorize("pay_invoice", amount=50, request_id="INV-3")
        wait_past(lost)
        t = bot.authorize("pay_invoice", amount=50, request_id="INV-3")
    guard(key, online=("127.0.0.1", port)).run(t, "pay_invoice", lambda: paid.append(50), amount=50)
    assert paid == [50]


def test_steps_are_per_agent(env):
    """Un agent ne peut pas bloquer l'etape d'un autre avec le meme request_id."""
    m, key, make, bot_allowed, port = env
    a, b = bot_allowed("pay_invoice"), bot_allowed("pay_invoice")
    with redirect_stdout(io.StringIO()):
        assert a.authorize("pay_invoice", amount=1, request_id="SHARED")
        assert b.authorize("pay_invoice", amount=1, request_id="SHARED")


def test_step_memory_validation():
    from amthe_guard import AmtheGuard
    with pytest.raises(ValueError):
        AmtheGuard("00" * 32, step_memory=-1)


def test_concurrent_retries_of_one_step_get_one_token(env):
    """Red team 2026-12-28 : douze demandes SIMULTANEES du meme request_id.
    Les controles d'idempotence se faisaient hors de la transaction
    d'ecriture et le jeton etait inscrit apres : jusqu'a 5 jetons pour la
    meme etape, donc 5 paiements avec des gardes distincts. Maintenant
    l'etape est prise sous le verrou d'ecriture : un seul jeton."""
    import threading
    m, key, make, bot_allowed, port = env
    bot = bot_allowed("pay_invoice")
    for trial in range(4):
        rid = f"RACE-{trial}"
        n = 12
        barrier, ok, denied = threading.Barrier(n), [], []

        def go():
            barrier.wait()
            try:
                with redirect_stdout(io.StringIO()):
                    ok.append(bot.authorize("pay_invoice", amount=499, request_id=rid))
            except m.ActionDenied as e:
                denied.append(e.reason)

        threads = [threading.Thread(target=go) for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(ok) == 1, (rid, len(ok))
        assert set(denied) == {"token_outstanding"} and len(denied) == n - 1
