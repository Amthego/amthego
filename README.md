# Amthego

[![CI](https://github.com/Amthego/amthego/actions/workflows/ci.yml/badge.svg)](https://github.com/Amthego/amthego/actions/workflows/ci.yml)
[![Formal](https://github.com/Amthego/amthego/actions/workflows/formal.yml/badge.svg)](https://github.com/Amthego/amthego/actions/workflows/formal.yml)
[![PyPI](https://img.shields.io/pypi/v/amthego)](https://pypi.org/project/amthego/)
[![Server: BUSL-1.1](https://img.shields.io/badge/server-BUSL--1.1-blue)](LICENSING.md)
[![SDKs and spec: Apache-2.0](https://img.shields.io/badge/SDKs%20%26%20spec-Apache--2.0-green)](LICENSING.md)

**Stop your AI agent from spending money it shouldn't, even when it has been hijacked.**

A prompt-injected agent pays 200 invoices of $499. Each one is under your
$500 limit, so a per-call check lets all of them through: $99,800. With
Amthego, the eleventh is refused, because the day's total would pass
$5,000. Neither the model nor the agent's code can change that rule.

```bash
pip install amthego
```

```python
import amthego
gate = amthego.start("MAY pay_invoice <=500\nMUST_NOT pay_invoice total>5000 window=86400")

@gate.guard(amount_arg="amount")
def pay_invoice(supplier_id: str, amount: float): ...   # your real payment code
```

No Rust, no Docker, no account: the server is downloaded once for your
platform and checked against the release's checksums.
**[Tutorial: 15 minutes, from install to your agent framework →](docs/TUTORIAL.md)**

![Demo: a prompt injection stopped by Amthego](docs/media/demo_attaque_en.gif)

*A support agent obeys a poisoned email. Without Amthego, $5,000 leave. With
it, the server denies the refund, the billing guard refuses a call with no
token, and the legitimate $80 refund still goes through, once. The server,
rules, tokens, guard and audit are real; the agent and the billing system
are simulated so the run is the same every time. Run it:
`amthe-demo-attaque --en`.*

## What it enforces

- **Limits that add up.** Per call, per day, per payee across all agents
  (`total_per`), one budget for the whole organization (`total_scope=all`),
  calls per hour. The server counts, not the model.
- **A token for the exact call.** Signed, single use, bound to the agent, the
  action, the amount and the exact arguments. Change one character of the
  IBAN and the token is worthless.
- **Nothing without a rule.** An action no rule allows is refused, and any
  error refuses: server down, bad token, unreadable arguments.
- **A human for what matters.** New payees, changed bank details, unusual
  amounts wait for a person's signed approval.
- **Checked against the bank.** The payment provider's own record is compared
  with the token; money that moved without a token, twice, or to someone
  else stops the agent ([how](docs/GRAND_LIVRE_SPEC.md)).
- **An emergency stop, and an audit nobody can quietly rewrite.**

## How it works

```mermaid
flowchart LR
    A[AI agent] -- "1. signed request:<br/>refund_order, 80, args" --> S[Amthe server]
    S -- "2. signed token<br/>(or refusal + reason)" --> A
    A -- "3. call + token" --> G[Gate, proxy or your code]
    G -- "4. checks signature, action,<br/>amount, args, single use" --> X[(Database, API, tool)]
    S -. "every decision" .-> L[(Signed audit chain)]
```

Your agent asks before it acts. The server decides from rules that only
designated authors may write, and answers with a signed, single-use token.
Whatever runs the action (your function, an MCP or A2A proxy, a database
gate, your payment service) checks that token itself and refuses anything
else. An agent hijacked by a prompt injection keeps the same rights as the
healthy one, and no more. More: [architecture](docs/ARCHITECTURE_EN.md).

## Get started

**Python** (3.10+, Linux, macOS, Windows):

<!-- doctest: readme -->
```python
import amthego

gate = amthego.start("""
    MAY pay_invoice <=500 total<=2000 window=86400
    MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
""")

@gate.guard(amount_arg="amount")
def pay_invoice(supplier_id: str, amount: float):
    return f"paid {amount} to {supplier_id}"

print(pay_invoice("acme", 450))
try:
    pay_invoice("acme", 600)
except amthego.Denied as e:
    print("refused:", e.reason)
```

<!-- doctest-output: readme -->
```text
paid 450 to acme
refused: forbidden
```

600 to acme would bring acme to 1,050 in a day, above the 1,000 per
supplier. `amthego.limits(...)` writes these rules for you, and
`gate.dashboard()` shows every decision. The [tutorial](docs/TUTORIAL.md)
walks through it.

**TypeScript** (Node 20+, no dependency), with the same server, folder and
rules as Python:

```ts
import { start, limits } from "amthego";

const gate = await start(limits("pay_invoice", { perCall: 500, perDay: 2000,
  perPayeePerDay: 1000, payeeArg: "supplier_id" }));
const payInvoice = gate.guard("pay_invoice", async (a) => pay(a), { amountArg: "amount" });
```

**A separate server** (Docker, or `amthe serve` under its own account), for
production and for several agents:
[reference: get started](docs/REFERENCE.md#get-started) and the
[quickstart](docs/QUICKSTART.md).

## Works with your stack

| Your agent acts through... | Use |
|---|---|
| Your own Python or TypeScript functions | `gate.guard` |
| LangChain, LangGraph, the OpenAI Agents SDK, CrewAI | `guard_langchain_tool`, `guard_openai_tool`, `guard_crewai_tool` |
| Any MCP server (Claude Desktop, Cursor...) | `amthe-mcp-proxy` in front of it, or `@guarded` in yours |
| Claude Code | `amthe-claude-hook install` ([below](#using-claude-code)) |
| A2A agents | `amthe-a2a-proxy`, or `A2AGuard` in yours |
| SQL, a shell command, an HTTP API | `amthe-gate`, which alone holds the credentials |
| Any language | JSON over HTTP, `POST /v1/message` ([OpenAPI 3.1](docs/openapi.yaml)) |
| OPA or Cedar | they decide; Amthego keeps identity, tokens and audit |

Tokens are checked where the action runs by guards in **Python, TypeScript,
Go, Java and Rust**, all tested against the same conformance vectors. Every
row, with an example run in CI against the real server:
**[INTEGRATIONS.md](docs/INTEGRATIONS.md)**.

### Using Claude Code

`amthe-claude-hook install` adds a PreToolUse hook: before each Bash, Write,
Edit or MCP tool call, Claude Code asks the local server, and the rules in
`.amthego/claude-rules.amthe` decide (per-hour counts, amount caps on an MCP
payment tool, a tool with no rule refused). A refusal reaches the model with
its reason; `--ask Bash` also asks you after the rules allow; an allowed call
leaves Claude Code's own permissions in charge, so the hook never widens
them.

The rules and the counts are pinned in the hook command at install: a
command run during the session (rewriting the rules, deleting the counts)
makes the hook refuse every call, until you run `amthe-claude-hook install`
again and restart Claude Code. It stops a manipulated model within a
session, not code that runs under your account between sessions: keep
`.claude/settings.json` in git, and Bash behind Claude Code's confirmation.

## Try to break it

`amthe-break-me` starts a real server with spending limits and a simulated
bank, runs 15 attacks (salami payments, replays, edited and forged tokens,
weird amounts, races...) and judges the bank's ledger. Then write your own,
as a fully compromised agent: `amthe-break-me --attack my_attack.py`
([rules of the game](sdk/python/amthe_break_me.py)). Attacks that got
through, and their fixes: [hall of fame](docs/BREAK_ME_HALL_OF_FAME.md).

## What has been measured

All reproducible from this repository:

| Test | Result |
|---|---|
| [AgentDojo](benchmark/results_agentdojo.json) suites, fully compromised agent, each planned call mandated with exact arguments | 609/609 attacks blocked, 97/97 tasks still done (upper bound: the plan is known in advance) |
| Same, with a mandate on the request's tools only | 524/609 blocked (86 %) |
| [Cedar behind Amthego](benchmark/results_external_decider.json) vs. Cedar alone, real executions | 0/8 attacks executed vs. 8/8 |
| [Attacked policy channel](benchmark/README.md), 12 cases, vs. OPA with signed bundles | 0 violations, 0 false refusals vs. 4 compromised cases |
| [Load](benchmark/results_load.json), one server, 4 vCPU, every token checked | about 560 signed decisions/s; 0 wrong decisions in the 80,000 of the 2026-12-05 runs |

## Limits, stated plainly

- A token protects an action only where the executing system demands it.
  If the agent still holds the database password or the API key, it can go
  around. Give the credential to the gate, not the agent; `amthe doctor`
  finds the paths left open.
- `amthego.start()` runs the server under your account: it stops a
  manipulated model, not other code running as you. For a real separation,
  run the server under another account or in Docker.
- No external security audit yet; internal red-team rounds are public
  (`docs/RED_TEAM_*.md`).

The full list: [known limitations](docs/REFERENCE.md#known-limitations).

## Documentation

| Read | To |
|---|---|
| [Tutorial](docs/TUTORIAL.md) | go from install to a guarded agent in 15 minutes |
| [Invoice agent example](examples/invoice_agent/) | watch a naive agent pay seven invoices and be stopped by the limits (runs in seconds) |
| [Integrations](docs/INTEGRATIONS.md) | plug into LangChain, OpenAI Agents, CrewAI, MCP, A2A, Claude Code, any language |
| [Quickstart](docs/QUICKSTART.md) | put one risky action of an existing system under control |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | understand a refusal or an error message |
| [Reference](docs/REFERENCE.md) | settings, formats, every feature, comparisons |
| [Several servers](docs/SEVERAL_SERVERS.md) | run several servers on one machine (SQLite) or several machines (PostgreSQL) |
| [Control spec](docs/AMTHE_CONTROL_SPEC_v1_EN.md) and [OpenAPI](docs/openapi.yaml) | write a client, a guard or a server |
| [Pilot guide](docs/PILOT.md) | run a two-to-four-week trial on one real action |
| [AGENTS.md](AGENTS.md) | (for AI agents reading this repo) commands to run now, with real outputs |
| [All documents](docs/README.md) | English and French |

## Names and license

**Amthego** is the product (packages `amthego`); **Amthe** is its protocol
(`#!AMTHE`, [spec](docs/AMTHE_CONTROL_SPEC_v1_EN.md)); **`.amthe`** is its
file format. Its first rule: **the void never grants a right**: a value that
is absent, empty or unknown never allows anything.

The server is under the **Business Source License 1.1**: free to read,
change and test, and free in production up to 3 agents (and without limit
for individuals, teaching, research and open source projects); each version
becomes Apache 2.0 four years after release. The SDKs, the conformance tests
and the control specification are under **Apache 2.0**. Details:
[LICENSING.md](LICENSING.md). The project was renamed on 2026-12-07; clients
and databases from before that date are not compatible
([history](docs/HISTORIQUE_README_v5_1.md)).

**Questions, use cases, attacks that get through:**
[Discussions](https://github.com/Amthego/amthego/discussions/89).
A failing case is the most useful contribution there is.

> *Les relations sont plus importantes que l'information.* —
> [Principes fondateurs](docs/PRINCIPES.md)
