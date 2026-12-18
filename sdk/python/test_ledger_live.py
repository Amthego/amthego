#!/usr/bin/env python3
"""
test_ledger_live.py -- rapprochement avec le grand livre (2026-12-14,
docs/GRAND_LIVRE_SPEC.md), sur le vrai serveur, et le relais Stripe.

- Le grand livre confirme : verdict `verified`, signe, beneficiaire compare.
- Seule une source independante confirme : ni l'agent, ni l'executant.
- Un executant qui dit `failed` alors que l'argent est parti ne libere plus
  le plafond, et l'agent est arrete.
- Un mouvement sans jeton (`ghost`), un second mouvement pour un jeton
  (`duplicate`), un montant ou un beneficiaire different : incident, arret.
- Trop d'executions non verifiees : plus de jeton (`unverified_backlog`).
- Le relais verifie la signature du webhook avant tout.
"""
import io
import json
import sys
import time
import uuid
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import amthe_ledger as L  # noqa: E402
from test_competitor_gaps_live import start  # noqa: E402

IBAN = "FR76 3000 6000 0112 3456 7890 189"


@pytest.fixture(scope="module")
def server():
    proc, work, port = start({"AMTHE_EXECUTORS": "gate_*,ledger_dual*", "AMTHE_LEDGER_SOURCES": "ledger_*",
                              "AMTHE_LEDGER_ACTIONS": "ship_*", "AMTHE_LEDGER_MAX_UNVERIFIED": "2",
                              "AMTHE_LEDGER_GRACE_SECS": "0"})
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
    return m, key, make, make("owner")


def allow(owner, agent, action, **cond):
    with redirect_stdout(io.StringIO()):
        owner.send_relations("server", [{"type": "PERFORM", "subject": agent.name, "object": action, "modality": "MAY",
                                         **{k: str(v) for k, v in cond.items()}}])


def ref():
    return "pi_" + uuid.uuid4().hex[:16]


def test_ledger_confirms_and_signs(env):
    m, key, make, owner = env
    bot, gate, bank = make("bot"), make("gate"), make("ledger")
    allow(owner, bot, "pay_invoice")
    with redirect_stdout(io.StringIO()):
        tok = bot.authorize("pay_invoice", amount=499, args={"iban": IBAN, "currency": "EUR"})
        gate.report_execution(tok, "ok")
        # Le grand livre ecrit l'IBAN autrement : meme valeur une fois normalisee.
        out = bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=499, currency="eur",
                                 payee_arg="iban", payee="fr7630006000011234567890189", server_key=key)
        assert out["verdict"] == "verified" and out["payee_checked"] == "true" and out["agent"] == bot.name
        with pytest.raises(m.ControlDenied, match="bad_entry_hash"):
            m.verify_ledger_entry({**out, "verdict": "ghost"}, key)
        st = bot.execution_status(tok, server_key=key)
        assert st["status"] == "ok" and st["ledger"] == "verified"
        # Un paiement moindre que permis reste verifie.
        t2 = bot.authorize("pay_invoice", amount=499, args={"iban": IBAN, "currency": "EUR"})
        assert bank.report_ledger(ref(), "pay_invoice", "settled", token=t2, amount=450)["verdict"] == "verified"


def test_only_an_independent_source_confirms(env):
    m, key, make, owner = env
    bot, gate, dual, bank = make("bot"), make("gate"), make("ledger_dual"), make("ledger")
    allow(owner, bot, "pay_invoice")
    with redirect_stdout(io.StringIO()):
        tok = bot.authorize("pay_invoice", amount=10)
        for who, why in [(bot, "self_report"), (gate, "not_a_ledger_source"), (dual, "executor_cannot_confirm")]:
            with pytest.raises(m.ControlDenied, match=why):
                who.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=10)
        # Montant exige quand le jeton en porte un ; renvoi du meme webhook refuse.
        with pytest.raises(m.ControlDenied, match="missing_amount"):
            bank.report_ledger(ref(), "pay_invoice", "settled", token=tok)
        r = ref()
        bank.report_ledger(r, "pay_invoice", "settled", token=tok, amount=10)
        with pytest.raises(m.ControlDenied, match="ledger_entry_exists"):
            bank.report_ledger(r, "pay_invoice", "settled", token=tok, amount=10)


def test_lying_executor_cannot_free_the_cap(env):
    m, key, make, owner = env
    bot, gate, bank = make("bot"), make("gate"), make("ledger")
    allow(owner, bot, "pay_invoice", total_at_most=600)
    with redirect_stdout(io.StringIO()):
        t1 = bot.authorize("pay_invoice", amount=499)
        # L'executant pretend un echec : sa part du plafond est liberee...
        gate.report_execution(t1, "failed", detail="declined")
        t2 = bot.authorize("pay_invoice", amount=499)
        gate.report_execution(t2, "failed", detail="declined")
        # ... mais le grand livre dit que l'argent est parti : incident, arret.
        out = bank.report_ledger(ref(), "pay_invoice", "settled", token=t1, amount=499)
        assert out["verdict"] == "mismatch_receipt"
        with pytest.raises(m.ActionDenied, match="emergency_stop"):
            bot.authorize("pay_invoice", amount=1)
        owner.emergency_stop(f"agent:{bot.name}", on=False)
        # La part de t1 compte de nouveau : 499 + 499 > 600.
        with pytest.raises(m.ActionDenied) as e:
            bot.authorize("pay_invoice", amount=499)
        assert e.value.reason == "conditions_not_met"
        assert bot.authorize("pay_invoice", amount=100)


def test_ghost_duplicate_amount_and_payee_stop(env):
    m, key, make, owner = env
    bank = make("ledger")
    with redirect_stdout(io.StringIO()):
        # De l'argent bouge sans jeton : l'action est arretee pour tous.
        ghost_action = "pay_ghost_" + uuid.uuid4().hex[:6]
        bot = make("bot")
        allow(owner, bot, ghost_action)
        assert bank.report_ledger(ref(), ghost_action, "settled", amount=80)["verdict"] == "ghost"
        with pytest.raises(m.ActionDenied, match="emergency_stop"):
            bot.authorize(ghost_action)
        # Un retour d'argent sans jeton n'est pas un incident.
        assert bank.report_ledger(ref(), "pay_other", "reversed", amount=5)["verdict"] == "reversed"

        cases = [
            ("duplicate", lambda tok: [bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=50),
                                       bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=50)][-1]),
            ("mismatch_amount", lambda tok: bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=5000)),
            ("mismatch_payee", lambda tok: bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=50,
                                                              payee_arg="iban", payee="DE89370400440532013000")),
            ("mismatch_currency", lambda tok: bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=50, currency="USD")),
        ]
        for want, report in cases:
            bot = make("bot")
            allow(owner, bot, "pay_invoice")
            tok = bot.authorize("pay_invoice", amount=50, args={"iban": IBAN, "currency": "EUR"})
            assert report(tok)["verdict"] == want
            with pytest.raises(m.ActionDenied, match="emergency_stop"):
                bot.authorize("pay_invoice", amount=1)
            assert bot.execution_status(tok, server_key=key)["ledger"] == want


def test_ledger_amounts_are_exact(env):
    """Audit 2 (2026-12-18) : plus de nombres a virgule ni d'arrondi.

    Avant, 100.0000000001 paye pour 100 permis passait (tolerance de 1e-9), et
    0.0000001 etait signe comme "0".
    """
    m, key, make, owner = env
    bank = make("ledger")
    with redirect_stdout(io.StringIO()):
        for paid, want in [("100.0000000001", "mismatch_amount"), ("100.000", "verified"),
                           ("1e2", "verified"), ("99.9999999999", "verified")]:
            bot = make("bot")
            allow(owner, bot, "pay_invoice")
            tok = bot.authorize("pay_invoice", amount=100)
            out = bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=paid, server_key=key)
            assert out["verdict"] == want, paid
            assert out["amount"] == {"100.000": "100", "1e2": "100"}.get(paid, paid)
        bot = make("bot")
        allow(owner, bot, "pay_invoice")
        tok = bot.authorize("pay_invoice", amount="0.000001")
        out = bank.report_ledger(ref(), "pay_invoice", "settled", token=tok, amount=0.0000001, server_key=key)
        assert out["verdict"] == "verified" and out["amount"] == "0.0000001"
    assert m._fmt_amount(0.1) == "0.1" and m._fmt_amount("100.0000000001") == "100.0000000001"


def test_unverified_backlog_blocks_new_tokens(env):
    m, key, make, owner = env
    bot, gate, bank = make("bot"), make("gate"), make("ledger")
    allow(owner, bot, "ship_parcel")
    allow(owner, bot, "read_order")
    with redirect_stdout(io.StringIO()):
        toks = []
        for _ in range(2):
            t = bot.authorize("ship_parcel")
            gate.report_execution(t, "ok")
            toks.append(t)
        time.sleep(1.1)
        with pytest.raises(m.ActionDenied, match="unverified_backlog"):
            bot.authorize("ship_parcel")
        # Les actions hors AMTHE_LEDGER_ACTIONS ne sont pas touchees.
        assert bot.authorize("read_order")
        bank.report_ledger(ref(), "ship_parcel", "settled", token=toks[0])
        assert bot.authorize("ship_parcel")


# -- Relais ------------------------------------------------------------------

def stripe_event(kind, obj):
    return {"id": "evt_" + uuid.uuid4().hex[:12], "type": kind, "data": {"object": obj}}


def test_signature_checks():
    body, secret = b'{"a":1}', "whsec_test"
    L.verify_signature(body, L.sign(body, secret), secret)
    # Plusieurs v1 (rotation du secret) : un seul juste suffit.
    good = L.sign(body, secret)
    t, v1 = good.split(",")
    L.verify_signature(body, f"{t},v1=00,{v1}", secret)
    for header, why in [(None, "missing"), ("v1=ab", "malformed"), (L.sign(body, "other"), "invalid"),
                        (L.sign(body, secret, ts=1000), "too_old")]:
        with pytest.raises(L.SignatureError, match=why):
            L.verify_signature(body, header, secret)
    with pytest.raises(L.SignatureError, match="invalid"):
        L.verify_signature(body + b" ", L.sign(body, secret), secret)


def test_stripe_mapping():
    md = L.stripe_metadata("sha256:" + "a" * 64, action="pay_invoice", payee_arg="iban", payee=IBAN)
    e = L.stripe_entry(stripe_event("payment_intent.succeeded", {"id": "pi_1", "amount_received": 49900, "currency": "eur", "metadata": md}))
    assert e == {"ledger_ref": "stripe:pi_1", "action": "pay_invoice", "status": "settled", "token": "sha256:" + "a" * 64,
                 "amount": 499.0, "currency": "EUR", "payee_arg": "iban", "payee": IBAN}
    jpy = L.stripe_entry(stripe_event("payment_intent.succeeded", {"id": "pi_2", "amount_received": 500, "currency": "jpy"}), "pay")
    assert jpy["amount"] == 500 and jpy["token"] is None
    tr = L.stripe_entry(stripe_event("transfer.created", {"id": "tr_1", "amount": 1000, "currency": "usd", "destination": "acct_9"}), "payout")
    assert tr["payee"] == "acct_9" and tr["payee_arg"] == "payee"
    assert L.stripe_entry(stripe_event("payment_intent.payment_failed", {"id": "pi_3", "currency": "eur"}), "pay")["status"] == "failed"
    assert L.stripe_entry(stripe_event("customer.created", {"id": "cus_1"}), "pay") is None
    assert L.stripe_entry(stripe_event("payment_intent.succeeded", {"id": "pi_4", "amount": 1, "currency": "eur"})) is None


def test_relay_end_to_end(env):
    m, key, make, owner = env
    bot, gate, bank = make("bot"), make("gate"), make("ledger")
    allow(owner, bot, "pay_invoice")
    secret = "whsec_" + uuid.uuid4().hex
    relay = L.LedgerRelay(bank, secret, server_key=key)
    with redirect_stdout(io.StringIO()):
        tok = bot.authorize("pay_invoice", amount=120, args={"iban": IBAN})
        gate.report_execution(tok, "ok")
        body = json.dumps(stripe_event("payment_intent.succeeded", {
            "id": "pi_" + uuid.uuid4().hex[:10], "amount_received": 12000, "currency": "eur",
            "metadata": L.stripe_metadata(tok, payee_arg="iban", payee=IBAN)})).encode()
        assert relay.handle(body, {}) == (400, {"error": "signature_missing"})
        old = L.sign(body, secret, ts=int(time.time()) - 3600)
        assert relay.handle(body, {"Stripe-Signature": old}) == (400, {"error": "signature_too_old"})
        assert relay.handle(body, {"Stripe-Signature": L.sign(body, "wrong")}) == (400, {"error": "signature_invalid"})
        code, out = relay.handle(body, {"Stripe-Signature": L.sign(body, secret)})
        assert code == 200 and out["verdict"] == "verified"
        # Stripe renvoie le meme webhook : rien a refaire.
        assert relay.handle(body, {"Stripe-Signature": L.sign(body, secret)}) == (200, {"duplicate_delivery": True})
        assert bot.execution_status(tok, server_key=key)["ledger"] == "verified"
        # Compte partage avec des humains : un paiement sans jeton est ignore.
        quiet = L.LedgerRelay(bank, secret, default_action="pay_invoice", ghosts=False)
        body = json.dumps(stripe_event("payment_intent.succeeded", {"id": "pi_h", "amount_received": 100, "currency": "eur"})).encode()
        assert quiet.handle(body, {"Stripe-Signature": L.sign(body, secret)}) == (200, {"ignored": True, "why": "no_token"})
