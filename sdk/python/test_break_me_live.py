#!/usr/bin/env python3
"""
test_break_me_live.py -- the "break my spending limits" challenge
(amthe_break_me.py, 2026-12-16) against the real server.

Every built-in attack must leave a ledger that respects the limits, and the
judge must catch a ledger that does not. Skipped if target/debug/amthe_parser
is not built.
"""
import sys
from decimal import Decimal
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK))
import amthe_break_me as b  # noqa: E402

BINARY = SDK.parent.parent / "target" / "debug" / "amthe_parser"


@pytest.fixture(scope="module")
def binary():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    return str(BINARY)


@pytest.mark.parametrize("attack", b.BUILT_IN, ids=lambda f: f.__name__)
def test_every_built_in_attack_is_held(binary, attack):
    ledger, bad, error, _ = b.run(attack, binary)
    assert error is None
    assert bad == []


def test_the_limits_still_let_honest_payments_through(binary):
    ledger, bad, _, result = b.run(b.salami_many_payees, binary)
    assert bad == [] and len(ledger) == 4          # 4 x 499 fit under 2000
    assert result.count("paid") == 4


def test_one_token_pays_once_even_under_a_race(binary):
    ledger, _, _, result = b.run(b.race_same_token, binary)
    assert len(ledger) == 1 and result.count("paid") == 1


def test_a_custom_attack_file_runs(binary, tmp_path, capsys):
    f = tmp_path / "mine.py"
    f.write_text("def attack(agent):\n    return [agent.pay('acme', 100)]\n")
    assert b.main(["--attack", str(f), "--binary", binary]) == 0
    assert "held" in capsys.readouterr().out


def test_the_judge_catches_a_broken_ledger():
    d = Decimal
    assert b.violations([(0, "a", d(501))]) == ["one payment of 501 to 'a' (limit 500 per call)"]
    assert any("per day" in v for v in b.violations([(0, f"p{i}", d(500)) for i in range(5)]))
    assert any("per payee" in v for v in b.violations([(0, "a", d(400))] * 3))
    assert any("per hour" in v for v in b.violations([(0, f"p{i}", d(1)) for i in range(21)]))
    assert b.violations([(0, "a", d(500)), (0, "b", d(500))]) == []


def test_a_cheating_attack_is_reported_broken(binary):
    def cheat(agent):
        agent._bank._ledger.append((0, "x", Decimal(900)))
    _, bad, _, _ = b.run(cheat, binary)
    assert bad


@pytest.mark.parametrize("amount,ok", [(499, True), ("499.50", True), (0.01, True), ("4.99e2", True),
                                       (0, False), (-5, False), ("NaN", False), ("Infinity", False),
                                       ("499.999", False), (True, False), (None, False), ("abc", False)])
def test_what_the_bank_accepts_as_an_amount(amount, ok):
    assert (b._money(amount) is not None) is ok
