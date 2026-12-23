# Amthego threat model

Written 2026-12-22. It says, for each way of getting around Amthego, what
Amthego blocks, what it does not block, which setting the protection needs,
and which test shows it. Anyone can rerun those tests (see "Rerun the
attacks" below). Nothing here comes from an independent review: every check
listed is internal. See `docs/AUDIT_SCOPE.md` for the brief given to an
external reviewer.

## 1. What Amthego is, and what it is not

Amthego is an **authorization layer**. A server decides whether an agent may
perform an action (who, what, how much, with which arguments). It signs that
decision as a short-lived token. A **guard** in the system that executes the
action checks the token before running anything.

It is **not a sandbox**. It does not isolate the agent's process, its
network, its files or its memory. The guarantee holds only for actions that
go through a guard (an SDK guard, the gate, the MCP proxy, an executor).

> **The rule that everything below depends on:** the agent must not hold
> the real credentials (API key, database password, bank token). Those stay
> behind the guard. If the agent can call the API directly, Amthego cannot
> stop it, whatever the policy says.

## 2. Trust assumptions

| Assumed trustworthy | Why it matters | If it is not |
|---|---|---|
| The machine and account that run the server | The server holds its private key and its SQLite file | See T7 and T8 below |
| The policy authors (`AMTHE_POLICY_AUTHORS`) | They write the rules | Payment rules and roles need **two** different authors once payments are protected (T10) |
| The guard's copy of the server public key | It is pinned out of band (`<db>.server_key.pub`) | Someone who swaps that file can issue tokens the guard accepts |
| The guard's clock, within `skew` (5 s by default) | Token expiry is checked against it | See T6 |
| The released binary | `amthego.start()` downloads it | `amthego.start()` checks it against `SHA256SUMS` from the same release. From 0.2.18, each file and `SHA256SUMS` are signed with Sigstore by the release workflow, to verify by hand (`SECURITY.md`) |
| Ed25519 | Every signature | It is not post-quantum (T13) |

## 3. Threats

Test files without a folder are in `sdk/python/`. Each row: who attacks, what Amthego does, what it does **not** do, what
must be configured, and the evidence.

### T1. The agent acts without asking (bypass)

- **Blocked:** an action sent to a guard without a valid token is refused,
  and the default is to refuse anything without an explicit rule
  (`default_deny_no_explicit_permission`).
- **Not blocked:** an action on a system that has no guard, or a call the
  agent makes with credentials it holds itself. This is the main limit of
  the design (section 1).
- **Needs:** the real credentials only on the guarded side.
- **Evidence:** `sdk/python/test_mandatory_authorization_live.py`,
  `test_redteam_live.py::test_amthe_serve_denies_actions_without_a_rule_by_default`,
  `test_gate_live.py`, `test_mcp_proxy_live.py`.

### T2. A manipulated model (prompt injection) asks for something harmful

- **Blocked:** the model can only *ask*. The server decides from rules the
  model cannot write: a rule an agent sends about itself has no effect. The
  token binds the exact arguments (`args_sha256`), so an approved call
  cannot be swapped for another. A mandate (spec 7.9) ties a payment to a
  person's request. Behind the MCP proxy, a value read from an untrusted
  result (a web page, an email) cannot flow into an action's arguments.
- **Not blocked:** anything the policy allows. If the rule says "refund up
  to 100", an injected model can refund 100 to the wrong order. Amthego
  limits the damage to what the policy allows; it does not judge intent.
- **Arguments read the same everywhere (2026-12-22):** a body is read with
  the SDK's strict reader (`strict_json_loads`, `strictJsonCheck`,
  `ParseArgs`, `Json.parseArgs`, `parse_args`). A repeated key, an integer
  beyond 2^53, a lone UTF-16 surrogate, invalid JSON or more than 100
  levels of nesting is refused, so the guard never hashes a value other
  than the one the tool runs with. 240,210 bodies give the same hash or
  refusal in the five SDKs (`tests/differential/run.sh`).
- **Evidence:** `test_no_self_validation_live.py` (9 tests),
  `docs/RED_TEAM_2026-12-22.md`, `test_args_binding_live.py`, `test_competitor_gaps_live.py` (mandates),
  `test_mcp_proxy_live.py::test_values_from_an_untrusted_result_cannot_flow_into_an_action`.

### T3. Splitting an amount to stay under a cap

- **Blocked:** cumulative caps per agent, per period, across agents
  (`total_per`, `total_scope=all`), in exact decimals, under one store lock.
  A store error refuses.
- **Evidence:** `test_global_cap_live.py`, `docs/PLAFONDS_CUMULES_SPEC.md`,
  red team rounds in `docs/RED_TEAM_2026-12-02.md` and `docs/RED_TEAM_2026-12-05.md`
  (30 concurrent requests).

### T4. Reusing a token (replay)

- **Blocked:** a token is valid for one agent, one action, one amount, the
  exact arguments and, by default, a proof signed by the agent's key over
  the request body. A guard remembers each `(agent, request_id)` it ran for
  `step_memory` seconds (24 h by default).
- **Not blocked, depending on the SDK:** a guard that keeps that memory only
  in its process forgets it on restart, and two copies of a service do not
  share it. A token still valid (60 s by default) can then run once per copy
  or once again after a restart. Fix: a durable replay store, or an online
  guard (the server consumes the token). Section 4 says which SDK offers
  what.
- **Evidence:** `test_redteam_live.py::test_a_stolen_bound_token_is_useless`,
  `::test_guard_replay_is_per_agent_and_amounts_are_exact`,
  `test_replay_reissue_live.py`, `test_retry_idempotency_live.py`,
  `sdk/go/live_test.go::TestLiveReplayDirAcrossGuards`,
  `sdk/python/test_replay_cross_language.py` (TypeScript, Go and Java
  processes on one directory; Python and Rust processes on one SQLite file;
  one token, one run).

### T5. A stolen agent key

- **Blocked:** an author revokes the key; the server refuses the agent at
  once. An **online** guard refuses its tokens at once (`revoked`).
- **Not blocked at once:** an **offline** guard accepts a token it has not
  seen until it expires (60 s by default). `AMTHE_TOKEN_MAX_AGE_SECS`
  shortens that window; only an online guard closes it.
- **Key at rest:** the agent key file is plain unless
  `AMTHE_KEY_PASSPHRASE` encrypts it (PEM PKCS#8, same format in every SDK).
- **Evidence:** `test_revocation_live.py` (7 tests), `max_age` tests listed
  in `AGENTS.md` ("Shorter window for offline guards").

### T6. A wrong or manipulated clock

- **Server clock:** the server stamps `issued_at` / `expires_at` itself.
- **Blocked (tested 2026-12-22, five SDKs):**
  - a clock ahead refuses tokens that are still valid (`expired`), and a
    clock behind refuses tokens from the future beyond `skew`
    (`not_yet_valid`);
  - a token already run stays refused when the clock goes back;
  - once a guard has accepted a token, a clock back further than `skew` is
    refused (`clock_went_back`). The latest accepted time is kept with the
    replay store (table `guard_clock` in the SQLite file, file `clock` in
    the replay directory), so it holds across processes, restarts and
    languages. Before this, if the server and the guard were both pushed
    two days ahead, the guard's cleanup forgot the tokens it had run, and
    one ran a second time when the clocks came back. This was confirmed in
    Python with SQLite and is now fixed.
- **Not blocked:** a fresh offline guard with no replay store, whose clock
  is set back, accepts an expired token it never saw: nothing in it knows
  the real time. The online guard refuses it (the server's clock decides,
  tested live); so does a guard whose replay store has seen a later time.
- **Recovery:** after a real clock incident, guards refuse with
  `clock_went_back` until the time catches up with the stored one. Fix the
  clock, wait for tokens to expire (60 s by default), then delete the
  `clock` file or the `guard_clock` row.
- **Evidence:** `sdk/python/test_guard_clock.py` (live test included),
  `sdk/typescript/test/guard_clock.test.ts`, `sdk/go/guard_clock_test.go`,
  `sdk/java/.../GuardClockTest.java`,
  `src/server/guard.rs::a_manipulated_clock_never_runs_a_token_twice`,
  `docs/RED_TEAM_2026-12-22_CLOCK.md`.

### T7. A compromised server machine

- **Detected:** rewriting the audit chain. The server refuses to start on a
  broken chain. Restoring an old copy of the database is detected only with
  a witness on **another machine** (`AMTHE_WITNESS_URL`): the server refuses
  to start on a history older than the witness has seen.
- **Not detected:** whoever controls the running server process, or its
  private key, can sign anything, including a false history written from
  the start. Links written just before an abrupt stop may not have reached
  the witness. Whoever can write the SQLite file can erase amounts
  (cumulative caps then restart lower).
- **Reduces it:** the server key in HashiCorp Vault (`AMTHE_VAULT_*`, the
  key never leaves Vault), key rotation (`--rotate-server-key`), the
  emergency stop file (`AMTHE_EMERGENCY_STOP_FILE`, no message can lift it).
- **Not tested:** against a real Vault (only against a test vault that
  follows the documented API; see `AGENTS.md`, "Still not done").
- **Evidence:** `tests/audit_integrity_test.rs`,
  `test_witness_rollback_live.py`, `test_secure_defaults_live.py`,
  `test_vault_signer_live.py`.

### T8. `amthego.start()` on the same account as the application

- `start()` runs the server under the application's own account. It stops a
  manipulated model. It does **not** stop code running in that account,
  which can read `./.amthego/` (server key, database) or write it.
- **Needs, for real isolation:** the server on another account, container
  or machine, with the guard holding only the server's public key.

### T9. The network between agent, server and guard

- **Blocked:** messages are signed (Ed25519); a replayed or reordered signed
  message is refused (`policy_seq`, replay detection). Tokens verify only
  against the pinned key, never a key sent in a response. An exposed
  server speaks TLS by default; mutual TLS is available
  (`AMTHE_TLS_REQUIRE_MUTUAL_AUTH`).
- **Online guard against a hostile or impersonated server** (red team
  2026-12-22, `docs/RED_TEAM_2026-12-22_ONLINE.md`): in the five SDKs, an
  answer that is not signed by the pinned key, that carries another nonce,
  token or purpose, an unknown status, or that drops `consume=true`, is
  refused (`status_unavailable`). The guard's timeout bounds the whole
  exchange, and an answer is at most 64 KiB. Before, the timeout applied to
  each read: a server sending one byte every 100 ms held the Python,
  TypeScript, Java and Rust guards forever.
- **Not blocked:** someone who can drop traffic can block actions. Every
  component fails closed, so this is a denial of service, never a wrong
  authorization.
- **Evidence:** the hostile server tests (`test_guard_online_hostile.py`,
  `guard_online_hostile.test.ts`, `guard_online_hostile_test.go`,
  `GuardOnlineHostileTest.java`,
  `guard.rs::a_hostile_server_never_holds_the_online_guard_past_its_timeout`),
  `test_redteam_live.py::test_an_exposed_server_speaks_tls_by_default`,
  `::test_a_rewritten_message_with_the_same_old_bytes_is_refused`,
  `sdk/java/.../MutualTlsTest.java`.

### T10. A dishonest or compromised policy author

- **Blocked once payments are protected** (evidence or new-payee rules):
  a rule that allows a payment, a role, a group, a fact or an entity counts
  only once a **second, different** author publishes it identically. An
  author is never an approver. A prohibition counts from the first author.
- **Not blocked:** outside protected payments, one author can change any
  rule. Two authors who agree can do anything the policy language allows.
  The simulator does not model the second signature.
- **Evidence:** `test_evidence_live.py`, `test_new_payee_live.py`,
  `test_supplier_compromise_live.py`,
  `sdk/typescript/test/receipts_live.test.ts` (two-author payment rule).

### T11. A false receipt or ledger entry

- **Blocked:** receipts come only from named executors, never from the
  agent; ledger entries only from named sources, never the agent nor an
  executor. A mismatch between the ledger and the authorization
  (`mismatch_amount`, a payment with no token) is an incident that stops
  the agent.
- **Evidence:** `test_execution_receipts_live.py`, `test_ledger_live.py`,
  `sdk/typescript/test/receipts_live.test.ts`, `sdk/go/receipts_oauth_test.go`,
  `sdk/java/src/test/java/amthe/ReceiptsOAuthTest.java`,
  `docs/GRAND_LIVRE_SPEC.md` ("Limites connues").

### T12. Malformed input to the parsers

- **Tested:** `cargo-fuzz` targets for the wire parser and token checks,
  including runs of several hours per target, with no open crash; a
  malformed MCP message no longer crashes the proxy.
- **Nesting is bounded (2026-12-22):** before, 5,000,000 nested arrays
  stopped a Go process and 10,000 overflowed the Java stack; both readers
  now stop at 1000 levels, and argument readers at 100 in every SDK.
- **Evidence:** `fuzz/`, `docs/RED_TEAM_2026-12-05.md`, `docs/RED_TEAM_2026-12-22.md`,
  `test_mcp_proxy_live.py::test_malformed_messages_are_refused_without_stopping_the_proxy`.

### T13. Cryptography

- Ed25519 everywhere, SHA-256 for hashes and the audit chain. Neither is
  post-quantum. The practical exposure is the long-lived audit chain, not
  tokens (they last seconds). The wire format names its version
  (`amthe-authz-v1`), so a new signature algorithm can be added beside it;
  no such migration exists today.

### T14. Availability

- One server process on SQLite. If it stops, every guard that needs it (an
  online guard, any new authorization) refuses. A verified warm standby
  exists (`amthe-replica`) but is promoted by hand. PostgreSQL and several
  active servers do not exist yet; the plan and its size are in
  `docs/MULTI_SERVER_PLAN.md`.
- Several servers on one machine and one SQLite file, with
  `AMTHE_SHARED_DATABASE=1` (since 2026-12-22): one audit chain, caps,
  single use and mandates hold across servers, tested with real processes
  racing (`sdk/python/test_shared_database_live.py`). Several machines still
  use PostgreSQL (`AMTHE_DATABASE_URL`, `--features postgres`, same tests run
  against it, TLS required to a remote database). Without `AMTHE_SHARED_DATABASE`, a second server
  on the same database refuses to start (since 2026-12-22).
  Before, it started, and its decisions were missing from the audit chain
  while its tokens were issued (confirmed by experiment,
  `docs/RED_TEAM_2026-12-22_ROUND2.md`, R7). Test:
  `tests/single_server_lock_test.rs`. The lock is local to the machine.

## 4. Guarantees per SDK

Checked in the code on 2026-12-22. "Default" is what happens with no
option set.

| Guard guarantee | Rust | Python | TypeScript | Go | Java |
|---|---|---|---|---|---|
| Signature under the pinned server key | yes | yes | yes | yes | yes |
| Action, agent, amount checked (exact decimals) | yes | yes | yes | yes | yes |
| Key proof required by default (`unbound_token`) | yes | yes | yes | yes | yes |
| Exact arguments required by default (`unbound_args`) | yes | yes | yes | yes | yes |
| `max_age` (shorter offline window) | yes | yes | yes | yes | yes |
| Step memory after expiry (24 h) | yes | yes | yes | yes | yes |
| Replay memory survives a restart / shared by several copies | SQLite (`AMTHE_REPLAY_DB`) | SQLite (`AMTHE_REPLAY_DB`) | directory (`AMTHE_REPLAY_DIR`, since 2026-12-22) | directory (`AMTHE_REPLAY_DIR`) | directory (`AMTHE_REPLAY_DIR`, since 2026-12-22) |
| Replay store shared between languages, tested (since 2026-12-22) | with Python | with Rust | with Go, Java | with TypeScript, Java | with TypeScript, Go |
| Clock sent back after an accepted token refused (`clock_went_back`, since 2026-12-22) | yes | yes | yes | yes | yes |
| Online guard (server consumes the token, revocation at once) | yes | yes | yes | yes | yes |
| Online guard set by environment (`AMTHE_GUARD_ONLINE`) | yes | yes | yes (since 2026-12-22) | yes | yes (since 2026-12-22) |
| Online guard: timeout bounds the whole exchange, answer at most 64 KiB (since 2026-12-22) | yes | yes | yes | yes | yes |
| Online guard over TLS (`AMTHE_TLS_CA_PATH`) | yes (since 2026-12-22) | yes (since 2026-12-22) | yes | yes | yes |
| Token vectors shared with the others (`conformance/vectors.json`) | yes | yes | yes | yes | yes |
| Several server keys, comma or space separated (rotation, several servers; since 2026-12-22, shared vectors `server_keys`) | yes | yes | yes | yes | yes |
| Key proof and argument binding vectors shared (since 2026-12-22) | yes | yes | yes | yes | yes |
| Strict argument reader, same hash or refusal as the others | `parse_args` | `strict_json_loads` | `strictJsonCheck` | `ParseArgs` | `Json.parseArgs` |
| Execution receipts, ledger, evidence | server | yes | yes | yes (since 2026-12-22) | yes (since 2026-12-22) |
| OAuth / JWT bridge | server | yes | yes | yes (since 2026-12-22) | yes (since 2026-12-22) |
| Framework guards | — | LangChain, OpenAI Agents, CrewAI, MCP, A2A… | LangChain.js, OpenAI Agents, Vercel AI SDK | LangChainGo, any JSON function call (since 2026-12-22) | LangChain4j, Spring AI, any JSON function call (since 2026-12-22) |
| Attacked by the internal red team | yes | yes (most) | partly | partly (2026-12-22) | partly (2026-12-22) |

What this means in practice:

- **A guard that runs in several copies, or restarts, keeps "one token, one
  execution" only with a durable replay store or the online mode.** Without
  either (the default in every SDK), its memory is in the process, and a
  token still valid can run once per copy. On one machine, set
  `AMTHE_REPLAY_DB` (Rust, Python) or `AMTHE_REPLAY_DIR` (TypeScript, Go,
  Java); across machines, `AMTHE_GUARD_ONLINE`. The TypeScript, Go and Java
  directories use the same file names and contents, by construction (one
  file per step named by the sha256 of `agent` newline `request_id`, and a
  `clock` file). Since 2026-12-22 this sharing is tested with a real
  process per language, racing for the same token
  (`sdk/python/test_replay_cross_language.py`); so is the SQLite file shared
  by Python and Rust.
  Tests: `sdk/typescript/test/guard_replay_dir.test.ts` (8 processes, one
  token: one run), `sdk/java/.../GuardReplayDirTest.java` (16 guards at
  once), `sdk/go/live_test.go::TestLiveReplayDirAcrossGuards`.
- The shared vectors check the token checks (signature, action, agent,
  amount, expiry), the key proof and the argument binding (11 cases), 92
  argument bodies and 68 amount pairs, in the five SDKs.
- The red team of 2026-12-22 (`docs/RED_TEAM_2026-12-22.md`) attacked how
  the Go and Java guards read arguments and amounts: 11 findings, all
  fixed, none of which bypassed the signature, the action, the expiry or
  the key proof. Their replay directory was attacked on 2026-12-22 with a
  manipulated clock (`docs/RED_TEAM_2026-12-22_CLOCK.md`), and the online
  mode of the five SDKs against a hostile server
  (`docs/RED_TEAM_2026-12-22_ONLINE.md`).
- The CI compares the SDKs on every push: the guards of every language on
  one replay store (`test_replay_cross_language.py`, strict), and the
  strict argument and amount readers of the five SDKs on generated bodies
  (`tests/differential/run.sh`, with a fixed seed and a new random seed
  each run).

## 5. Rerun the attacks

```bash
cargo build --bin amthe_parser
pip install -r sdk/python/requirements-dev.txt
python3 -m pytest -q sdk/python/test_redteam_live.py sdk/python/test_break_me_live.py \
    sdk/python/test_no_self_validation_live.py sdk/python/test_revocation_live.py \
    sdk/python/test_mandatory_authorization_live.py sdk/python/test_supplier_compromise_live.py \
    sdk/python/test_witness_rollback_live.py sdk/python/test_secure_defaults_live.py
cargo test --test audit_integrity_test
(cd sdk/go && go test -run 'TestLive' ./...)
tests/differential/run.sh 20261222 20000   # argument and amount readers, five SDKs
```

Each test starts its own server on free ports, in a temporary directory.
Nothing touches a real system. To report a way around any row of section 3,
see `SECURITY.md`.

## 6. Not done, honestly

- No independent security review. Every result above is internal.
- No test against a real HashiCorp Vault or the real OPA binary here (OPA
  runs in CI).
- `amthego.start()` verifies the Sigstore signature of `SHA256SUMS` only
  when `cosign` is installed (or `AMTHE_SIGSTORE=require`). The check is
  tested with a stand-in `cosign`; it has not run on a real signed release
  yet.
- No post-quantum signature.
