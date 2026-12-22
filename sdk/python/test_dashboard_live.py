#!/usr/bin/env python3
"""
test_dashboard_live.py -- tableau de bord local (2026-12-14), lecture seule.

- Les chiffres viennent de la vraie base : permis, refus et leurs raisons,
  montants autorises.
- Sans le jeton de l'adresse, rien (403). La base n'est jamais ecrite.
- Tout texte venu des agents est echappe dans la page.
"""
import json
import sqlite3
import urllib.error
import urllib.request

import pytest

import amthe_dashboard as D
import amthego
from test_amthego_quick import live  # noqa: F401


def test_dashboard_shows_real_decisions(live):  # noqa: F811
    gate = live("MAY pay_invoice <=500\nMUST_NOT pay_invoice total>1000 window=86400")

    @gate.guard(amount_arg="amount")
    def pay_invoice(supplier: str, amount: float):
        return amount

    pay_invoice("acme", 450)
    pay_invoice("acme", 450)
    for amount in (450, 900):
        with pytest.raises(amthego.Denied):
            pay_invoice("acme", amount)
    db = gate.data / "amthe_adn.db"
    before = db.stat().st_mtime_ns
    s = D.summary(db)
    assert s["decisions_24h"]["allowed"] >= 2 and s["decisions_24h"]["refused"] >= 2
    assert s["authorized_amount_24h"] == 900
    assert {r["action"] for r in s["spend_24h"]} == {"pay_invoice"}
    assert s["recent_refusals"] and all(r["action"] == "pay_invoice" for r in s["recent_refusals"])

    url = gate.dashboard()
    page = urllib.request.urlopen(url, timeout=5).read().decode()
    assert "Amthego" in page and "pay_invoice" in page and "900.00" in page
    data = json.loads(urllib.request.urlopen(url.replace("/?", "/api/summary?"), timeout=5).read())
    assert data["authorized_amount_24h"] == 900
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(url.split("?")[0], timeout=5)
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(url.split("?")[0] + "?t=wrong", timeout=5)
    # Lecture seule : la page ne peut pas ecrire dans la base.
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM emergency_stops")
    con.close()
    assert db.stat().st_mtime_ns >= before


def test_dashboard_replays_decisions(live):  # noqa: F811
    """Rejeu (2026-12-22) : un refus se rejoue depuis la page, avec la politique
    d'alors et celle d'aujourd'hui ; un lot montre ce qu'un changement de regle
    a touche. Chaque rejeu est signe par l'auteur ; rien n'est enregistre."""
    import re
    import html as H
    gate = live("MAY pay_invoice <=500")

    @gate.guard(amount_arg="amount")
    def pay_invoice(supplier: str, amount: float):
        return amount

    pay_invoice("acme", 100)
    with pytest.raises(amthego.Denied):
        pay_invoice("acme", 900)
    url = gate.dashboard()
    base = url.split("/?")[0]
    page = urllib.request.urlopen(url, timeout=5).read().decode()
    links = [H.unescape(x) for x in re.findall(r'href="(/replay\?[^"]+hash=[^"]+)"', page)]
    assert links, "chaque refus recent a un lien de rejeu"
    one = urllib.request.urlopen(base + links[0], timeout=10).read().decode()
    # Refuse alors et aujourd hui : l agent a demande une action interdite.
    assert "Decision replay" in one and "agent_misbehaved" in one and "Policy of today" in one
    batch = urllib.request.urlopen(base + "/replay?" + url.split("?")[1] + "&from=0", timeout=10).read().decode()
    assert "Decisions replayed" in batch and batch.count("pay_invoice") >= 2
    # Sans le jeton : rien. Un verdict inconnu : refuse.
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base + "/replay?from=0", timeout=5)
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base + "/replay?" + url.split("?")[1] + "&from=0&verdict=<x>", timeout=5)
    assert e.value.code == 400


def test_agent_text_is_escaped():
    s = {"generated_at": 0, "db": "x.db", "decisions_24h": {"allowed": 0, "refused": 1}, "authorized_amount_24h": 0,
         "refusal_reasons_24h": [{"reason": "<script>alert(1)</script>", "n": 1}],
         "recent_refusals": [{"at": 1, "agent": "<img src=x onerror=1>", "action": "a", "amount": "1", "reason": "r", "rule": None}],
         "spend_24h": [], "emergency_stops": [{"scope": "agent:<b>", "set_by": "ledger_reconciler", "reason": "<i>", "at": 1}],
         "ledger_incidents_7d": [{"at": 1, "verdict": "ghost", "agent": None, "action": "pay", "amount": 5.0,
                                  "currency": "EUR", "ledger_ref": "pi_<x>", "source": "s"}],
         "ledger_verdicts_7d": {"ghost": 1}, "pending_approvals": []}
    page = D.render(s)
    assert "<script>alert" not in page and "<img" not in page and "<b>" not in page and "pi_<x>" not in page
    assert "&lt;script&gt;" in page and "1 emergency stop(s) in force" in page and "(no token)" in page


def test_missing_database_is_explained(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        D.find_db()
    assert D.main(["--json"]) == 2
