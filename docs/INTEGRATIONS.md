# Integrations

Amthego sits between your agent and the actions it takes. Pick the row that
matches how your agent acts today.

| Your agent acts through... | Use | Where |
|---|---|---|
| Your own Python or TypeScript functions | `gate.guard` from `amthego.start()` | [Tutorial](TUTORIAL.md) |
| LangChain tools, a LangGraph `ToolNode` | `guard_langchain_tool` | [below](#langchain-and-langgraph) |
| The OpenAI Agents SDK | `guard_openai_tool` | [below](#openai-agents-sdk) |
| CrewAI | `guard_crewai_tool` | [below](#crewai) |
| An MCP server you did not write | `amthe-mcp-proxy` in front of it | [below](#mcp) |
| Your own MCP server | `@guarded` on each tool | [below](#mcp) |
| Claude Code | `amthe-claude-hook install` | [below](#claude-code) |
| A2A agents | `amthe-a2a-proxy`, or `A2AGuard` in yours | [below](#a2a) |
| SQL, a shell command, an HTTP API | `amthe-gate`, which alone holds the credentials | [QUICKSTART E](QUICKSTART.md#e-sql-a-shell-command-or-an-http-api) |
| Your own HTTP service | `AmtheGuard.execute` in the service | [QUICKSTART A](QUICKSTART.md#a-your-own-service-http) |
| Any language | `POST /v1/message` (JSON) | [below](#any-language-json-over-http), [OpenAPI](openapi.yaml) |
| OPA or Cedar already decide | Amthego asks them, and keeps identity, tokens and audit | [spec 7.10](AMTHE_CONTROL_SPEC_v1_EN.md#710-external-decider-opa-or-cedar-added-2026-12-06) |
| An API that takes OAuth access tokens | the token as an RFC 9396 JWT | [spec 7.12](AMTHE_CONTROL_SPEC_v1_EN.md#712-oauth-bridge-added-2026-12-06) |

Two rules hold whatever you choose:

1. **The check must be the only way to the action.** If the agent still has
   the database password or the API key, it can skip the check. Give the
   credential to the gate, the proxy or the service, not to the agent.
   `amthe doctor`, run as the agent, looks for the paths you missed.
2. **Every error refuses.** Server unreachable, bad token, unreadable
   arguments: the action does not run.

The framework examples below use the gate from `amthego.start()`; any of
them also takes an `amthe_connect.Connector` to reach a separate server
(`Connector("agent_support")`, with `AMTHE_SERVER_PUBLIC_KEY` and
`AMTHE_PORT`). Each is run by `sdk/python/test_docs_live.py` with the real
framework installed, and each adapter has its own test with a scripted model
driving the real framework (`sdk/python/test_frameworks_live.py`).

## LangChain and LangGraph

`pip install "amthego[langchain]"`

<!-- doctest: langchain requires=langchain_core -->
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

<!-- doctest-output: langchain -->
```text
refunded 80.0 on order 42
Refused by Amthego: action "refund_order", reason conditions_not_met, rule "MAY refund_order <=100 total<=300 window=86400". The tool was not run.
```

The guarded tool keeps the name, description and argument schema, so the
model sees the same tool. Put it wherever the original went:
`create_react_agent(model, [safe_refund])`, `ToolNode([safe_refund])`,
`llm.bind_tools([safe_refund])`. `on_deny="raise"` raises
`amthego.Denied` instead of returning the refusal to the model.

## OpenAI Agents SDK

`pip install "amthego[openai-agents]"`

<!-- doctest: openai-agents requires=agents -->
```python
import asyncio, json
import amthego
from agents import Agent, function_tool
from agents.tool_context import ToolContext
from amthe_frameworks import guard_openai_tool

gate = amthego.start("MAY refund_order <=100 total<=300 window=86400")

@function_tool
def refund_order(order_id: int, amount: float) -> str:
    """Refund a customer order."""
    return f"refunded {amount} on order {order_id}"

safe_refund = guard_openai_tool(refund_order, gate, amount_arg="amount")
agent = Agent(name="support", tools=[safe_refund])        # what you would hand to Runner.run

async def model_calls(args):                              # what the Runner does on a tool call
    raw = json.dumps(args)
    ctx = ToolContext(context=None, tool_name=safe_refund.name, tool_call_id="call_1", tool_arguments=raw)
    return await safe_refund.on_invoke_tool(ctx, raw)

print(asyncio.run(model_calls({"order_id": 42, "amount": 80})))
print(asyncio.run(model_calls({"order_id": 43, "amount": 5000})))
```

<!-- doctest-output: openai-agents -->
```text
refunded 80.0 on order 42
Refused by Amthego: action "refund_order", reason conditions_not_met, rule "MAY refund_order <=100 total<=300 window=86400". The tool was not run.
```

Only `on_invoke_tool` is replaced: the schema, guardrails, timeout and
approval settings of your `FunctionTool` stay as they were.

## CrewAI

`pip install "amthego[crewai]"`

<!-- doctest: crewai requires=crewai -->
```python
import amthego
from crewai.tools import tool
from amthe_frameworks import guard_crewai_tool

gate = amthego.start("MAY refund_order <=100 total<=300 window=86400")

@tool("refund_order")
def refund_order(order_id: int, amount: float) -> str:
    """Refund a customer order."""
    return f"refunded {amount} on order {order_id}"

safe_refund = guard_crewai_tool(refund_order, gate, amount_arg="amount")
print(safe_refund.run(order_id=42, amount=80))
print(safe_refund.run(order_id=43, amount=5000))
```

<!-- doctest-output: crewai -->
```text
...
refunded 80 on order 42
...
Refused by Amthego: action "refund_order", reason conditions_not_met, rule "MAY refund_order <=100 total<=300 window=86400". The tool was not run.
```

Give `safe_refund` to `Agent(tools=[...])`. Works with `@tool` functions and
with your own `BaseTool` subclasses.

## MCP

**A server you did not write.** Put the proxy in front of it, in your MCP
client's configuration (Claude Desktop, Cursor, any MCP client):

```json
{"mcpServers": {"files": {"command": "amthe-mcp-proxy",
   "args": ["--server-key", "/path/amthe_adn.db.server_key.pub", "--",
            "npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
   "env": {"AMTHE_AGENT": "agent_files", "AMTHE_PORT": "5050"}}}}
```

Each `tools/call` is asked first, with the tool's name as the action. A
refused call never reaches the MCP server; the model reads
`Refused by Amthego: tool "...", reason ...`. Other methods with effects
(`resources/read`, `prompts/get`, unknown methods) are asked as
`mcp.<method>`. Details and options: [QUICKSTART B](QUICKSTART.md#b-tools-of-an-mcp-server-you-did-not-write).

**Your own server.** One decorator per tool:

```python
from amthe_connect import guarded

@mcp.tool()
@guarded("refund_order", amount_arg="amount")
def refund_order(order_id: int, amount: float) -> str: ...
```

**A remote MCP server** (HTTP): `amthe mcp-remote`, see
[REFERENCE](REFERENCE.md).

## Claude Code

```bash
amthe-claude-hook install
```

Adds a PreToolUse hook: before each Bash, Write, Edit or MCP tool call,
Claude Code asks the local server, and the rules in
`.amthego/claude-rules.amthe` decide. A refusal reaches Claude with its
reason. An allowed call still goes through Claude Code's own permissions:
the hook never widens them. Limits and how the rules are pinned:
[README](../README.md#using-claude-code).

## A2A

A caller you control, an agent you did not write:

```bash
amthe-a2a-proxy --listen 127.0.0.1:9100 --upstream http://127.0.0.1:9000/a2a \
    --name billing --server-key amthe_adn.db.server_key.pub
```

Your own A2A agent (ASGI):

```python
from amthe_connect import A2AGuard
app = A2AGuard(app, name="billing")
```

Callers use `amthe_a2a.call(agent, url, "billing", "SendMessage", params)`:
each call carries its own token, bound to its exact `params`. Without a
shared replay store (`online=` or `replay_db=`), `A2AGuard` warns
(`ReplayScope`): a token is then single-use per process only.

## Any language: JSON over HTTP

The server takes the whole protocol as JSON on `POST /v1/message`
([OpenAPI](openapi.yaml)). A client needs three things: build the message,
sign it with Ed25519 over its canonical bytes
([spec section 4](AMTHE_CONTROL_SPEC_v1_EN.md#4-message-signature), with
test vectors in [`conformance/vectors.json`](../conformance/vectors.json)),
and POST it. This client uses only the standard library and the signing
helper:

<!-- doctest: rest -->
```python
import json, urllib.request, uuid
import amthego, amthe_signing

gate = amthego.start("billing_bot MAY refund_order <=100 total<=300 window=86400")
url = f"http://127.0.0.1:{gate.rest_port}/v1/message"
_, public_key, private_key = amthe_signing.generate_keypair()

def send(purpose, **intent):
    msg = {"version": "v5.0.0", "mode": "A",
           "meta": {"encoder": "billing_bot", "produced_by": "billing_bot", "public_key": public_key},
           "intent": {"purpose": purpose, "sender": "billing_bot", "receiver": "server", **intent}}
    msg["intent"]["signature"] = amthe_signing.sign_intent(msg, private_key)
    req = urllib.request.Request(url, json.dumps(msg).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)["intent"]

print(send("agent_register", name="billing_bot", capabilities="communication")["purpose"])
ok = send("action_request", action="refund_order", amount="80", request_id=uuid.uuid4().hex)
print(ok["decision"], "- token of", len(ok["authorization"]), "hex characters")
no = send("action_request", action="refund_order", amount="500", request_id=uuid.uuid4().hex)
print(no["decision"], no["reason"])
```

<!-- doctest-output: rest -->
```text
agent_register_ack
allowed - token of 128 hex characters
denied conditions_not_met
```

Every value is a JSON string (`"80"`, not `80`): the signature covers one
exact text, and a number has several spellings. The system that runs the
action then checks the token itself, with the server's public key obtained
out of band, never with the `server_key` field of the answer.

## Checking tokens where the action runs

The service that executes checks the token with the server's public key,
offline, in the language it is written in:

| Language | Install | Guard | Docs |
|---|---|---|---|
| Python | `pip install amthego` | `amthe_guard.AmtheGuard` | [`sdk/python`](../sdk/python) |
| TypeScript (Node 20+) | `npm install amthego` | `AmtheGuard` from `amthego` | [`sdk/typescript/README.md`](../sdk/typescript/README.md) |
| Go | `go get github.com/oliviergoyette30-commits/amthego/sdk/go` | `amthe.NewGuard` | [`sdk/go/README.md`](../sdk/go/README.md) |
| Java 17+ | Maven Central `io.github.oliviergoyette30-commits:amthego` (from 0.2.16) | `amthe.Guard` | [`sdk/java/README.md`](../sdk/java/README.md) |
| Rust | this repository (server crate) | `amthe_parser::server::guard` | [`src/server/guard.rs`](../src/server/guard.rs) |

Each checks the server's signature, the action, the amount, the exact
arguments, the agent's proof of possession, the time window and single use.
Single use across processes needs one of:

- the online check, where the server consumes the token: `online=` in
  Python, the `online` option in TypeScript, `Online` in Go,
  `online(host, port)` in Java and Rust;
- a shared store: `replay_db=` in Python and Rust, `ReplayDir` in Go.

All five guards are tested against the same conformance vectors
(`conformance/vectors.json`).
