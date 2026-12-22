# External security review: scope and brief

Written 2026-12-14 for whoever reviews Amthego from outside. The goal is a
short, focused review: the invariants below are what a customer relies on.
Breaking any one of them is a critical finding.

Report privately (see `SECURITY.md`). Published reviews so far are internal
(`docs/RED_TEAM_2026-11-27.md`, `-12-02`, `-12-05`, `-12-22`, `-12-22_CLOCK`,
`-12-22_ONLINE`); none is independent yet.

## Run it

```bash
cargo build --bin amthe_parser          # the server
cargo test --lib                        # ~690 unit tests
pip install -r sdk/python/requirements-dev.txt
python3 -m pytest -q sdk/python         # ~580 tests, most against the real server
```

Every live test starts a fresh server on free ports (`start()` in
`sdk/python/test_competitor_gaps_live.py`); copy one to write an attack.

## Invariants to attack

| # | Invariant | Where it is enforced |
|---|---|---|
| 1 | Only a policy author (`AMTHE_POLICY_AUTHORS`) can change rules; a rule an agent sends about itself has no effect | `src/server/action_authorization.rs` (`PolicyAuthors`, `decide`), `src/server/handler.rs` (STEP 2) |
| 2 | Nothing absent, empty or unreadable grants a right; a deny with an unreadable condition still applies | `Conditions::from_attrs`, `Rule::applies`, `src/server/policy_check.rs` |
| 3 | A token is valid once, for one agent, one action, one amount, the exact arguments and, by default, the agent's key | `src/server/handler.rs` (token issue), `sdk/python/amthe_guard.py`, `amthe_connect.py` (verification) |
| 4 | Cumulative caps cannot be bypassed by splitting, by many agents (`total_per`, `total_scope=all`), by flooding history, or by a store error | `src/server/handler.rs` (`action_request`, one store lock), `src/adn_store.rs` (`authorized_*`), `docs/PLAFONDS_CUMULES_SPEC.md` |
| 5 | A replayed or reordered signed message is refused (`policy_seq`, replay detection) | `src/server/handler.rs` (STEP 2-seq), `src/server/audit.rs` |
| 6 | The audit chain cannot be rewritten without detection; the server refuses to start on a broken chain | `src/server/audit.rs`, `src/adn_store.rs` |
| 7 | An emergency stop wins over every rule; the operator's file stop cannot be lifted by any message | `src/server/emergency.rs` |
| 8 | Human approval is bound to the same call (amount, arguments) and used once; approvers cannot approve themselves | `src/server/approval.rs` |
| 9 | Receipts come only from named executors, never the agent; ledger entries only from named sources, never the agent nor an executor; a ledger incident stops the agent | `src/server/receipt.rs`, `src/server/ledger.rs`, `docs/GRAND_LIVRE_SPEC.md` |
| 10 | The signed configuration cannot be changed or overridden silently | `src/server/signed_config.rs` |
| 11 | The server's private key never leaves the server (or Vault) | `src/server/server_key.rs` |
| 12 | The downloaded server binary is the released one | `sdk/python/amthe_bin.py` (SHA256SUMS from the same release) |

## Known limits (not findings)

The full list, threat by threat, with the evidence for each, is in
`docs/THREAT_MODEL.md`. Section 4 there compares the guards of the five SDKs.

Listed in "Still not done" in `AGENTS.md`, section 6 of
`docs/PLAFONDS_CUMULES_SPEC.md` and "Limites connues" in
`docs/GRAND_LIVRE_SPEC.md`. In short: the server trusts its own SQLite file
(someone with write access to it can erase amounts); `amthego.start()` runs
the server under the application's own account (it stops a manipulated
model, not code that can write `./.amthego/`); the binary checksum comes
from the same GitHub release as the binary (no independent signature yet).

## Most valuable to test first

1. Invariant 3 with the guard in each SDK (Python, TypeScript, Go, Java).
2. Invariant 4 under concurrency: many agents, many connections at once.
3. Invariant 1 and 2 with hostile rule text (Unicode, near-miss keys,
   compact syntax, `when=` expressions).
4. The wire parser (`src/server/parser.rs`) with malformed input.
