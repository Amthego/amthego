# Architecture

How a guarded action flows through Amthego, who holds which key, and where
each piece lives in the code. This page covers the control path, the part
that decides and enforces. The full French document, with every module of
the server, the older ones included, is [ARCHITECTURE.md](ARCHITECTURE.md).

## The pieces and who trusts whom

```mermaid
flowchart TB
    subgraph untrusted["Untrusted: may be hijacked by a prompt injection"]
        M[Model] --> A[Agent code<br/>AmtheAgent / gate / framework adapter]
    end
    subgraph server["Amthe server (amthe_parser, Rust)"]
        P[Policy<br/>rules from authors only] --> D[Decision<br/>caps, totals, counts, approvals, stops]
        D --> T[Signed token<br/>server key]
        D --> L[(Audit chain<br/>SQLite, signed links)]
    end
    subgraph exec["Where the action runs"]
        G[Guard<br/>AmtheGuard, proxy, amthe-gate] --> X[(Database, payment API, MCP tool)]
    end
    O[Rules author<br/>own key] -- "signed rules" --> P
    H[Human approver<br/>own key] -- "signed approval" --> D
    A -- "1. signed request" --> D
    T -- "2. token" --> A
    A -- "3. call + token + proof" --> G
    G -. "4. consume (online)" .-> D
    B[Payment provider records<br/>via ledger relay] -. "reconciliation" .-> D
    L -. "every link" .-> W[External witness<br/>other machine]
```

| Piece | Holds | Must not be reachable by the agent |
|---|---|---|
| Amthe server | its private key (`amthe_adn.db.server_key`, or in Vault), the database | the key file, the database |
| Rules author | the key that signs rules (`AMTHE_POLICY_AUTHORS`) | that key |
| Guard, proxy, gate | the server's **public** key, the real credential (database password, API key) | the credential |
| Agent | its own key (proves it is the agent the token names) | (it is the agent's) |
| Witness | its own copy of the chain's progress | (another machine) |

The agent can be fully compromised: it still cannot write rules (no author
key), mint a token (no server key), or reach the action without a token (it
does not hold the credential). That is the whole design.

## One guarded call

```mermaid
sequenceDiagram
    participant A as Agent
    participant S as Amthe server
    participant G as Guard (where the action runs)
    participant X as Database / API
    A->>S: action_request: action, amount, args_sha256, request_id (signed by the agent)
    S->>S: signature, replay, rules, caps and totals, stops, approvals
    S->>S: append decision to the signed audit chain
    alt allowed
        S-->>A: token: signed by the server, bound to agent, action, amount, args, 60 s
        A->>G: call + token + proof (signed by the agent's key over the body)
        G->>G: server signature, action, amount, exact args, proof, time window
        G->>S: token_status consume=true + token_proof (online mode)
        S-->>G: status=valid (signed; any later request gets "used")
        G->>X: run the action, with the guard's credential
        G-->>S: execution receipt (optional), then ledger reconciliation
    else denied
        S-->>A: reason (forbidden, conditions_not_met, default_deny...) and rule
    end
```

Every step refuses on error: a server that does not answer, a signature that
does not verify, a status other than `valid`, unreadable arguments.

## What the server checks

For an `action_request` (code: `src/server/handler.rs`, then
`src/server/action_authorization.rs`). Any failing check refuses; the
first three come before anything else, the order of the others does not
change the outcome:

1. **Message**: strict syntax (`parser.rs`), required fields (`validator.rs`),
   no `RELATION` block on an action request.
2. **Identity**: the Ed25519 signature against the sender's **registered**
   key (`signing.rs`). Revoked keys never verify.
3. **Replay**: a request identical to one already received is refused,
   without a token.
4. **Emergency stop**: wins over every rule (`emergency.rs`), including the
   operator's file switch that no message can lift.
5. **Rules**: only those signed by policy authors count, newest per author
   order (`policy_seq`). Conditions: amount, totals over a window
   (`total_per`, `total_scope`), counts, validity periods, facts, roles,
   resources, `when` expressions. A condition that cannot be evaluated keeps
   a prohibition in force; the void never grants.
6. **Mandates, approvals, external decider** when configured (`mandate.rs`,
   `approval.rs`, `external_decider.rs` for OPA or Cedar).
7. **Decision written** to the audit chain, signed, before the answer.
8. **Token**: signed by the server key (`server_key.rs`), recorded for live
   status and single use.

The decision function has a formal model in Lean, checked in CI
(`formal/`), and the token format is frozen in the specification
(`amthe-authz-v1`, [spec 7.3](AMTHE_CONTROL_SPEC_v1_EN.md#73-checking-a-token-system-that-executes-the-action)).

## Where things are

| Concern | Code | Spec |
|---|---|---|
| Wire format, signatures | `src/server/parser.rs`, `src/signing.rs`, `src/server/audit.rs` | sections 2 to 4 |
| JSON entry, REST API | `src/server/json_gateway.rs`, `src/server/rest_api.rs` | [openapi.yaml](openapi.yaml) |
| Rules and decisions | `src/server/action_authorization.rs`, `src/server/policy_verify.rs` | section 6, 7 |
| Tokens, live status | `src/server/server_key.rs`, `src/server/handler.rs` | 7.2, 7.3, 7.6 |
| Storage, audit chain | `src/adn_store.rs` | section 9 |
| Ledger reconciliation | `src/server/ledger.rs` | [GRAND_LIVRE_SPEC.md](GRAND_LIVRE_SPEC.md) |
| Guards | `sdk/python/amthe_guard.py`, `sdk/typescript/src/guard.ts`, `sdk/go/guard.go`, `sdk/java/.../Guard.java`, `src/server/guard.rs` | 7.3, 7.8 |
| One-call setup | `sdk/python/amthego.py`, `sdk/typescript/src/quick.ts` | |
| Framework adapters | `sdk/python/amthe_frameworks.py`, `sdk/python/amthe_connect.py` | |
| Proxies and gate | `sdk/python/amthe_mcp_proxy.py`, `amthe_a2a.py`, `amthe_gate.py`, `amthe_claude_hook.py` | |

## Files of a running server

In the server's working directory (`./.amthego/data/` with `amthego.start()`):

| File | Content | Protect |
|---|---|---|
| `amthe_adn.db` | rules, decisions, totals, tokens issued, audit chain | integrity: a changed link stops the server at start |
| `amthe_adn.db.server_key` | the server's private key (mode 0600) | secret |
| `amthe_adn.db.server_key.pub` | the public key every guard trusts | distribute out of band |
| `amthe_adn.db.rest_token` | Bearer token of the REST read routes (mode 0600) | secret |
| `owner.id`, `owner.key` | this project's rules author (`amthego.start()` only) | secret |
