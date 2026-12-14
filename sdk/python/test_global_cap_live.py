#!/usr/bin/env python3
"""
test_global_cap_live.py -- budget de toute l'organisation (2026-12-14,
`total_scope=all`), sur le vrai serveur.

Sans lui, chaque agent a son propre plafond : 200 agents a 5 000 par jour
font 1 000 000. Avec lui, la somme de TOUS les agents bute sur le plafond.
"""
import io
import sys
import uuid
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_competitor_gaps_live import start  # noqa: E402


@pytest.fixture(scope="module")
def server():
    proc, work, port = start({})
    yield work, port
    proc.terminate()
    proc.wait(timeout=15)


def test_all_agents_share_one_budget(server, monkeypatch):
    work, port = server
    monkeypatch.setenv("HOME", str(work))
    import amthe_llm_agent as m
    action = "pay_invoice_" + uuid.uuid4().hex[:6]

    def make(prefix):
        with redirect_stdout(io.StringIO()):
            a = m.AmtheAgent(f"{prefix}_{uuid.uuid4().hex[:8]}", "none", port=port)
            assert a.register()
        return a
    owner = make("owner")
    bots = [make("bot") for _ in range(4)]
    with redirect_stdout(io.StringIO()):
        # Chaque agent : 500 par paiement, 2 000 par jour ; l'organisation : 2 500 par jour.
        rules = []
        for b in bots:
            rules += [{"type": "PERFORM", "subject": b.name, "object": action, "modality": "MAY",
                       "amount_at_most": "500", "total_at_most": "2000", "total_window_secs": "86400"},
                      {"type": "PERFORM", "subject": b.name, "object": action, "modality": "MUST_NOT",
                       "total_above": "2500", "total_window_secs": "86400", "total_scope": "all"}]
        owner.send_relations("server", rules)
        paid = 0
        for b in bots:
            for _ in range(2):
                try:
                    b.authorize(action, amount=499)
                    paid += 499
                except m.ActionDenied as e:
                    assert e.reason in ("forbidden", "conditions_not_met"), e.reason
        # Chaque agent est sous ses 2 000 ; ensemble, ils s'arretent a 2 500.
        assert bots[0].authorize(action, amount=5)
        assert paid == 5 * 499
        with pytest.raises(m.ActionDenied):
            bots[0].authorize(action, amount=10)
