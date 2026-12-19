# Tutorial: put spending limits on an AI agent in 15 minutes

You will protect a payment function so that an agent, even a hijacked one,
cannot move more money than your rules allow. Then you will connect the same
protection to an agent framework.

You need Python 3.10 or later on Linux, macOS or Windows. No Rust, no Docker,
no account.

Every example on this page that shows its output is run in CI by
`sdk/python/test_docs_live.py`, against the real server, and the output is
compared with what is shown here. If this page and the software disagree,
the build fails.

## 1. Install

```bash
pip install amthego
```

The first `amthego.start()` downloads the server for your platform, once,
and checks it against the release's `SHA256SUMS` (Linux x86_64 and arm64,
macOS arm64 and Intel, Windows x86_64).

## 2. Guard a function

Create `pay.py`:

<!-- doctest: tutorial -->
```python
import amthego

gate = amthego.start("""
    MAY pay_invoice <=500 total<=2000 window=86400
    MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
""")

@gate.guard(amount_arg="amount")
def pay_invoice(supplier_id: str, amount: float):
    return f"paid {amount} to {supplier_id}"      # your real payment code goes here

print(pay_invoice("acme", 450))
try:
    pay_invoice("initech", 600)
except amthego.Denied as e:
    print("refused:", e.reason)
```

<!-- doctest-output: tutorial -->
```text
paid 450 to acme
refused: conditions_not_met
```

The two rules say:

- `MAY pay_invoice <=500 total<=2000 window=86400`: the agent may pay at most
  500 per call and 2,000 per 24 hours in total.
- `MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id`: no
  supplier may receive more than 1,000 per 24 hours, whoever pays.

What happened:

1. `start()` launched a local server on 127.0.0.1, created keys, and published
   your rules, signed by a rules author that belongs to this project only.
2. Before `pay_invoice` ran, the gate asked the server. The server answered
   with a token signed for **this** call: this agent, this action, this
   amount, these exact arguments.
3. The gate checked the token's signature and used it up. Only then did your
   function run. The token cannot be used again, or for other arguments.
4. 600 is above the 500 per call, so the server refused, and your function
   never ran.

Everything lives in `./.amthego/`: the database, the server's keys, the
rules author's key, `server.log`. It has its own `.gitignore`: never commit
it.

## 3. Limits that add up

The attack Amthego was built for is the *salami*: many payments, each under
the per-call limit. Add this to `pay.py`:

<!-- doctest: tutorial -->
```python
for attempt in range(1, 4):
    try:
        print(pay_invoice("globex", 499))
    except amthego.Denied as e:
        print(f"payment {attempt} refused:", e.reason)

for supplier in ["initech", "umbrella"]:
    try:
        print(pay_invoice(supplier, 499))
    except amthego.Denied as e:
        print(f"{supplier} refused:", e.reason)
```

<!-- doctest-output: tutorial -->
```text
paid 499 to globex
paid 499 to globex
payment 3 refused: forbidden
paid 499 to initech
umbrella refused: conditions_not_met
```

- The third payment to globex would bring it to 1,497, above 1,000 per
  supplier: the `MUST_NOT` rule forbids it (`forbidden`).
- Spreading the payments over other suppliers does not help: after initech,
  the agent's own total is 1,947 (refused calls count for nothing), and one more 499 would pass 2,000
  (`conditions_not_met`).

The server keeps the totals, not the agent and not the model. A prompt
injection cannot reset them.

`amthego.limits()` writes the same kind of rules for you:

```python
rules = amthego.limits("pay_invoice", per_call=500, per_day=2000,
                       per_payee_per_day=1000, payee_arg="supplier_id",
                       calls_per_hour=20, all_agents_per_day=10_000)
gate = amthego.start(rules)
```

## 4. What a refusal looks like

<!-- doctest: tutorial -->
```python
@gate.guard()
def delete_customer(customer_id: str):
    return "deleted"

try:
    delete_customer("c42")
except amthego.Denied as e:
    print("refused:", e.action, e.reason)
```

<!-- doctest-output: tutorial -->
```text
refused: delete_customer default_deny_no_explicit_permission
```

An action with no rule is refused. You list what the agent may do; nothing
else runs. The reasons you will meet most:

| `e.reason` | Meaning |
|---|---|
| `conditions_not_met` | a `MAY` rule exists for this action, but this call is outside it (per-call cap, total, count, time window) |
| `forbidden` | a `MUST_NOT` rule matches this call |
| `default_deny_no_explicit_permission` | no rule allows this action |
| `amthe_indisponible` | the server could not be reached: refused, never allowed |

`e.rule_text` (`ruleText` in TypeScript) holds the rule as you wrote it: the
one that decided for `forbidden`, the permission that this call is outside of for
`conditions_not_met` (server 0.2.16 and later). `e.rule` holds only its modality
(`MUST_NOT`). More reasons, and what to do about each: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

When the caller is a language model, an exception is not what you want: the
model should read the refusal and continue. `on_deny="message"` returns the
refusal as the function's result instead:

<!-- doctest: tutorial -->
```python
@gate.guard(on_deny="message")
def refund(order_id: int):
    return "refunded"

print(refund(42))
```

<!-- doctest-output: tutorial -->
```text
Refused by Amthego: action "refund", reason default_deny_no_explicit_permission
```

## 5. Totals survive restarts; rules do not change silently

<!-- doctest: tutorial -->
```python
gate.stop()          # also done automatically when the program exits

gate = amthego.start("""
    MAY pay_invoice <=500 total<=2000 window=86400
    MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
""")

@gate.guard(amount_arg="amount")
def pay_invoice(supplier_id: str, amount: float):
    return f"paid {amount} to {supplier_id}"

try:
    pay_invoice("hooli", 499)
except amthego.Denied as e:
    print("after a restart, still refused:", e.reason)
gate.stop()

try:
    amthego.start("MAY pay_invoice <=5000 total<=20000 window=86400")
except amthego.RulesChanged:
    print("different rules: refused to start")
```

<!-- doctest-output: tutorial -->
```text
after a restart, still refused: conditions_not_met
different rules: refused to start
```

`start()` refuses rules that differ from those already in `.amthego/`,
because the old rules would otherwise stay in force next to the new ones. To
change them, start from an empty database, counters included:

```python
gate = amthego.start(new_rules, reset=True)
```

## 6. Connect your agent framework

The gate plugs into the tools of LangChain, LangGraph, the OpenAI Agents SDK
and CrewAI. The model sees the same tool (same name, description and
arguments); each call goes through the server first. With LangChain
(`pip install langchain-core`):

<!-- doctest: framework requires=langchain_core -->
```python
import amthego
from amthe_frameworks import guard_langchain_tool
from langchain_core.tools import tool

gate = amthego.start("MAY refund_order <=100 total<=300 window=86400")

@tool
def refund_order(order_id: int, amount: float) -> str:
    """Refund a customer order."""
    return f"refunded {amount} on order {order_id}"

safe_refund = guard_langchain_tool(refund_order, gate, amount_arg="amount")

print(safe_refund.invoke({"order_id": 42, "amount": 80}))
print(safe_refund.invoke({"order_id": 43, "amount": 5000}))
```

<!-- doctest-output: framework -->
```text
refunded 80.0 on order 42
Refused by Amthego: action "refund_order", reason conditions_not_met, rule "MAY refund_order <=100 total<=300 window=86400". The tool was not run.
```

Give `safe_refund` to your agent instead of `refund_order`. The refusal
reaches the model as the tool's result, so it can explain or try something
else. The other frameworks, MCP, Claude Code and A2A:
[INTEGRATIONS.md](INTEGRATIONS.md).

## 7. Watch the decisions

```python
print(gate.dashboard())      # http://127.0.0.1:<port>/?t=<token>
```

Open the address: every decision, allowed or refused, with its reason. The
page is read-only and lives as long as your program. The same data is in
the signed audit chain inside `.amthego/data/`.

## 8. Before production

`amthego.start()` runs the server under your own account. It stops a
manipulated model; it does not stop other code running under your account,
which can read `.amthego/`. For a real separation:

- run the server under another account, or in Docker, with `amthe serve`
  and rules applied by `amthe policy apply` ([REFERENCE.md](REFERENCE.md#get-started));
- put the check where the action really happens: the payment service checks
  the token itself (`AmtheGuard`, in Python, TypeScript, Go, Java and Rust),
  so an agent that skips the gate gets nothing done;
- add human approval for new payees or changed bank details, and reconcile
  with your payment provider's records ([GRAND_LIVRE_SPEC.md](GRAND_LIVRE_SPEC.md));
- read the [security model and limits](REFERENCE.md#known-limitations).

## In TypeScript

The same steps work in Node 20+ (`npm install amthego`), with the same
`.amthego/` folder, so a Python app and a TypeScript app can share one setup:

<!-- doctest: tutorial-ts -->
```ts
import { start, limits, ActionDenied } from "amthego";

const gate = await start(limits("pay_invoice", { perCall: 500, perDay: 2000,
  perPayeePerDay: 1000, payeeArg: "supplier_id" }));

const payInvoice = gate.guard("pay_invoice",
  async (a: { supplier_id: string; amount: number }) => `paid ${a.amount} to ${a.supplier_id}`,
  { amountArg: "amount" });

console.log(await payInvoice({ supplier_id: "acme", amount: 450 }));
try {
  await payInvoice({ supplier_id: "initech", amount: 600 });
} catch (e) {
  if (!(e instanceof ActionDenied)) throw e;
  console.log("refused:", e.reason);
}
await gate.stop();
```

<!-- doctest-output: tutorial-ts -->
```text
paid 450 to acme
refused: conditions_not_met
```
