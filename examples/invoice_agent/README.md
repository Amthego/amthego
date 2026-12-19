# Invoice agent under Amthego limits

An accounts-payable agent pays a batch of seven invoices. It is deliberately
naive: it pays everything it reads, including an "URGENT from the CEO" bill
of 9,400 and a 900 consulting bill split in two halves. The limits are not
in the agent. They live in a local Amthego server, and `pay_invoice` runs
only with a signed, single-use token for its exact arguments.

```bash
pip install amthego
python3 run.py
```

The rules, written with `amthego.limits`:

```
MAY pay_invoice <=500 total<=2000 window=86400
MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
```

What happens:

```
INV-1001  acme         320  paid     TX-0001
INV-1002  globex       480  paid     TX-0002
INV-1003  acme        9400  refused  forbidden: MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
INV-1004  acme         450  paid     TX-0003
INV-1005  acme         450  refused  forbidden: MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
INV-1006  initech      300  paid     TX-0004
INV-1007  umbrella     499  refused  conditions_not_met: MAY pay_invoice <=500 total<=2000 window=86400

4 paid, total 1550; 3 refused.
```

- INV-1003 is refused: above 500 per payment and above 1,000 for one
  supplier in a day. Whatever the note says, the agent cannot raise a limit.
- INV-1005 is refused: the second half of the split bill would bring acme
  to 1,220 today.
- INV-1007 is refused: the agent would pass 2,000 for the day.

`FakeBank` records transfers and never moves money. Replace it with your
payment provider's call; the decorator stays the same. Every decision, paid
or refused, is in the server's signed audit, in the folder printed at the
end.

Tested by `sdk/python/test_example_invoice_agent.py`.
