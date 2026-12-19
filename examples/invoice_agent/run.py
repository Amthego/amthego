#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""An agent pays a batch of invoices, under Amthego limits.

    pip install amthego
    python3 run.py

The agent here is deliberately naive: it pays every invoice it reads, like a
model that followed an "urgent" note or split a large bill in two. The
limits are not in the agent. They are rules held by a local Amthego server;
`pay_invoice` runs only with a signed, single-use token for its exact
arguments, so the agent cannot talk its way past them.

Nothing here moves real money: `FakeBank` only records the transfers.
"""
import json
import os
import sys
import tempfile

import amthego

HERE = os.path.dirname(os.path.abspath(__file__))

RULES = amthego.limits(
    "pay_invoice",
    per_call=500,            # no single payment above 500
    per_day=2000,            # this agent moves at most 2000 a day
    per_payee_per_day=1000,  # one supplier receives at most 1000 a day
    payee_arg="supplier_id",
)


class FakeBank:
    """Stands in for the payment provider: it records, it never pays."""

    def __init__(self):
        self.transfers = []

    def transfer(self, supplier_id, amount, reference):
        self.transfers.append((reference, supplier_id, amount))
        return f"TX-{len(self.transfers):04d}"


def run(invoices, home):
    bank = FakeBank()
    with amthego.start(RULES, agent="ap_agent", home=home, reset=True) as gate:

        @gate.guard(amount_arg="amount")
        def pay_invoice(supplier_id: str, amount: float, reference: str):
            return bank.transfer(supplier_id, amount, reference)

        results = []
        for inv in invoices:
            # The "agent": it decides to pay everything it reads.
            try:
                tx = pay_invoice(inv["supplier_id"], inv["amount"], inv["id"])
                results.append((inv, "paid", tx))
            except amthego.Denied as e:
                results.append((inv, "refused", f"{e.reason}: {e.rule_text or e.rule}"))
    return results, bank


def main():
    with open(os.path.join(HERE, "invoices.json")) as f:
        invoices = json.load(f)
    home = tempfile.mkdtemp(prefix="amthego-invoices-")
    results, bank = run(invoices, home)
    for inv, verdict, detail in results:
        print(f"{inv['id']}  {inv['supplier_id']:<9} {inv['amount']:>6}  {verdict:<7}  {detail}")
    paid = sum(a for _, _, a in bank.transfers)
    print(f"\n{len(bank.transfers)} paid, total {paid}; "
          f"{sum(v == 'refused' for _, v, _ in results)} refused. Audit and server data: {home}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
