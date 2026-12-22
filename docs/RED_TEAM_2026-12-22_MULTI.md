# Red team, 2026-12-22: several servers on one database

Scope: `AMTHE_SHARED_DATABASE=1`, two or more `amthe_parser` processes on one
SQLite file, one machine. Rules: local copy only, test servers started by
the tests, no real key, no change to `main`, a flaw is confirmed only with a
test that reproduces it.

Tests: `sdk/python/test_shared_database_live.py` (4 tests, real processes),
`src/adn_store.rs::two_processes_on_one_database_keep_one_unbroken_chain`,
`src/server/mod.rs::single_server_lock_tests`.

## Summary

| # | Attack | Result |
|---|---|---|
| M1 | Two servers each keep the chain head in memory | **Confirmed earlier (R7), fixed**: entries now appended in a transaction after catching up; a forged entry that does not follow the head is refused (`chain_conflict`). |
| M2 | Race the cumulative cap from two servers | **Confirmed, fixed.** Without a write transaction around read-decide-record: 16 tokens on a cap of 15 (16 processes, 128 requests). With it: 15, six runs out of six. |
| M3 | Agent registered, then its key revoked and replaced, on A; used on B | Old key refused on B (revocations are read from the database). Without the registry reload, B did not even know the agent (`sender_not_registered_strict_mode`, mutation run); with it, B accepts the agent, then only its new key. |
| M4 | One token presented to both servers at once | One run. |
| M5 | One single-use mandate, 12 processes, two servers | One token, 11 `mandate_used_up`. |
| M6 | Emergency stop set on A, request on B | Refused at once. |
| M7 | A normal server next to shared ones, or the reverse | Refused to start (exclusive vs shared lock). |
| M8 | Rotate the server key, then present tokens of both eras | A guard holding both keys accepts both, once; online status signed by the new key; a guard with only the old key gets `status_unavailable` online (`test_secure_defaults_live.py`). |

## Mutations (each test must fail when its fix is removed)

- Chain catch-up removed (in `append_audit` and in `sync_with_peers`): the
  entry is not written, the server closes the connection instead of giving
  a token (`chain_conflict: audit entry not written`); the test fails.
- Registry reload removed: B does not know an agent registered on A
  (`sender_not_registered_strict_mode`); the tests fail.
- Write transaction around caps removed: 16 tokens on a cap of 15 in a race
  run (the test run uses the same 16-process race).

## Not done

- Several machines (PostgreSQL). See `docs/MULTI_SERVER_PLAN.md`.
- Per-minute anomaly and alert counters are per server: with two servers an
  agent can make twice as many requests before the anomaly stop.
