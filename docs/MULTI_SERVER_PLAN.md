# Several active servers on PostgreSQL: plan (not done)

Status, 2026-12-22: one server per database is now enforced (lock file);
guards accept several server keys. The `Store` trait, PostgreSQL and real
concurrency across servers are not done.

Written 2026-12-22. Nothing below exists yet. Today one server process
handles all decisions, on SQLite, with a verified warm standby promoted by
hand (`amthe-replica`, see AGENTS.md).

## Size of the work

Measured in `src/adn_store.rs`:

- 65 tables, about 245 SQL statements, 43 of them specific to SQLite
  (`INSERT OR ...`, `PRAGMA`, `rowid`, `BEGIN IMMEDIATE`, `VACUUM INTO`);
- 18 source files use `AdnStore` directly.

## What several servers must share, exactly once

These are the parts where two servers could otherwise both say yes:

1. **Single use of a token** (`token_status` with `consume=true`): one row,
   inserted under a unique key. PostgreSQL: `INSERT ... ON CONFLICT DO NOTHING`
   and check the row count.
2. **Cumulative caps** (`amount_at_most` over a period): read the sum and
   record the new amount in one `SERIALIZABLE` transaction, retried on
   serialization failure. A retry must not sign a second token.
3. **The audit chain**: one `seq` and one previous hash. Two writers need a
   single ordering point: a row lock on the chain head
   (`SELECT ... FOR UPDATE`), held while the entry is signed and written.
   This serializes every decision across servers; the measured 560
   decisions per second is the ceiling to compare against.
4. **`policy_seq`, mandates, approvals, emergency stop, key revocations**:
   read by every decision, so a change on one server must be seen by the
   next decision on any server. Read them in the decision's transaction, not
   from a per-process cache (today `authors_cache` and similar caches would
   need invalidation).
5. **The server signing key**: shared by all servers (same tokens, same
   JWKS), or one key per server listed in the JWKS. Guards today trust ONE
   key (`<db>.server_key.pub`); several keys change every SDK.

## Found by experiment (2026-12-22)

Two real server processes, started in the same folder (same SQLite file),
one owner, one bot, a rule `amount_at_most=100`, `total_at_most=150`:

| What | Result |
|---|---|
| An agent registered on server A, then used on B | B refuses (`sender_not_registered_strict_mode`): the agent registry is in memory. Fails closed. |
| Rules published on A | B sees them (read from the database). |
| Cumulative cap, 60 four times alternating A and B | 2 allowed, 2 refused: correct, the sums come from the database. |
| Audit chain | **B's allowed decision is missing from `audit_trail`**, while B issued its token. Each process keeps the chain head in memory (`HashChain`); B's `seq` was already taken, and `INSERT OR IGNORE` dropped the row without an error. |

So running two servers on one database was not just unsupported: it lost
audit entries silently. Since then the server takes an exclusive lock,
`<db>.server.lock`, at start and holds it until it ends; a second server on
the same database refuses to start (`tests/single_server_lock_test.rs`).
The lock is per machine: it may not protect two machines sharing a network
file system.

What several servers need, in order of risk, from this experiment:
1. the audit chain head read and written in one database transaction, not
   kept in memory;
2. the agent registry read from the database (today a restart or a second
   process does not see a registration made elsewhere);
3. the per-process caches (`authors_cache`, the knowledge-base entity cache)
   invalidated, or removed.

Guards are ready for several servers with different keys: since 2026-12-22,
every SDK's guard accepts several server public keys, separated by commas or
spaces (`conformance/vectors.json`, `server_keys`).

## Steps

1. A `Store` trait over today's `AdnStore`, with SQLite as the only
   implementation. No change in behaviour; all suites must pass unchanged.
2. A PostgreSQL implementation behind a cargo feature, tested against a
   throwaway PostgreSQL (`/usr/lib/postgresql/16/bin/initdb` is present in
   this container), running the same server test suite.
3. Concurrency tests with two server processes on one database: the same
   token consumed twice, caps pushed past their limit from both sides, the
   chain checked after a mixed run (`--verify-replica`).
4. A red-team round on the result, with the same rules as the others.

Rough estimate: steps 1 and 2 are the bulk, several days of work each; step
3 is where the real risks are found.

## Until then

- One active server; `amthe-replica` for a verified copy.
- `AMTHE_SQLITE_SYNC=normal` trades the last decisions on a power cut for
  throughput (about 750 to 800 per second).
