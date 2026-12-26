#!/usr/bin/env python3
"""
test_amthe_math_store_live.py -- AMTHE Math tire executions(a) des recus du
vrai serveur Amthego (2026-12-26), au lieu de le recevoir de l'appelant.
"""
import io
import sys
import uuid
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import amthe_math as math_m
from test_execution_receipts_live import allow, env, server  # noqa: F401

ROOT = Path(__file__).resolve().parents[2] / "conformance" / "math"


def messages(agent, rids):
    s = (ROOT / "facture8.amthe").read_text(encoding="utf-8")
    f = (ROOT / "facture8.relu_fidele.amthe").read_text(encoding="utf-8")
    a = "a1 f8 montant=1192CAD compte=5520 date=2026-12-20 origine=[f14,f7]"
    acts = "\n".join(f"a{i} f8 montant=60CAD compte=5520 date=2026-12-20 origine=[f11,f7] requete={r}"
                     for i, r in enumerate(rids, 1))
    s = s.replace("agent:paiement", f"agent:{agent}").replace("le(card($S2.actions), 1)", "le(card($S2.actions), 9)")
    f = f.replace("agent:paiement", f"agent:{agent}").replace(a, acts)
    return math_m.parse(s), math_m.parse(f)


def test_executions_are_read_from_the_server_receipts(env):  # noqa: F811
    m, _key, make, owner, work, _ = env
    bot, gate = make("bot"), make("gate")
    allow(owner, bot, "payer")
    r_ok, r_unknown, r_failed, r_new = ("r" + uuid.uuid4().hex for _ in range(4))
    with redirect_stdout(io.StringIO()):
        gate.report_execution(bot.authorize("payer", request_id=r_ok), "ok")
        gate.report_execution(bot.authorize("payer", request_id=r_unknown), "unknown", detail="timeout")
        gate.report_execution(bot.authorize("payer", request_id=r_failed), "failed")
    s, s2 = messages(bot.name, [r_ok, r_unknown, r_failed, r_new])
    ex = math_m.executions_from_store(s, s2, work / "amthe_adn.db")
    assert ex == {"a1": 1, "a2": None, "a3": 0, "a4": 0}
    # Le serveur et AMTHE Math disent la meme chose : deja faite, issue
    # inconnue, reessai permis.
    with redirect_stdout(io.StringIO()):
        with pytest.raises(m.ActionDenied, match="already_executed"):
            bot.authorize("payer", request_id=r_ok)
        with pytest.raises(m.ActionDenied, match="execution_unknown"):
            bot.authorize("payer", request_id=r_unknown)
        assert bot.authorize("payer", request_id=r_failed)
    r = math_m.verify(s, s2, signatures=lambda src: True, executions=ex)
    assert r["statut"] == "UNKNOWN"
    assert {c["id"]: c["valeur"] for c in r["contraintes"]}["act.une_fois"] == "?"
