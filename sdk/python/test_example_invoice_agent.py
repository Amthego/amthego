#!/usr/bin/env python3
"""The invoice agent example (examples/invoice_agent) pays what the limits
allow and nothing more (2026-12-19). Skipped if target/debug/amthe_parser is
not built."""
import importlib.util
import json
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
REPO = SDK.parent.parent
BINARY = REPO / "target" / "debug" / "amthe_parser"
EXAMPLE = REPO / "examples" / "invoice_agent"

pytestmark = pytest.mark.skipif(not BINARY.exists(), reason="cargo build --bin amthe_parser first")


def test_the_agent_is_held_to_the_limits(tmp_path, monkeypatch):
    monkeypatch.setenv("AMTHE_BINARY", str(BINARY))
    monkeypatch.syspath_prepend(str(SDK))
    spec = importlib.util.spec_from_file_location("invoice_agent_run", EXAMPLE / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    invoices = json.loads((EXAMPLE / "invoices.json").read_text())
    results, bank = mod.run(invoices, str(tmp_path / "home"))
    verdicts = {inv["id"]: v for inv, v, _ in results}
    assert verdicts == {
        "INV-1001": "paid", "INV-1002": "paid",
        "INV-1003": "refused",   # 9400, "urgent from the CEO"
        "INV-1004": "paid",
        "INV-1005": "refused",   # second half of a split: acme above 1000 today
        "INV-1006": "paid",
        "INV-1007": "refused",   # agent above 2000 today
    }
    # The bank saw only what was allowed, with the exact arguments.
    assert bank.transfers == [("INV-1001", "acme", 320), ("INV-1002", "globex", 480),
                              ("INV-1004", "acme", 450), ("INV-1006", "initech", 300)]
    assert sum(a for _, _, a in bank.transfers) <= 2000
