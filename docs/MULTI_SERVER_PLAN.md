# Several active servers: status and plan

To set it up, read [SEVERAL_SERVERS.md](SEVERAL_SERVERS.md). This page is
the design record: how it was built, found and measured.

Status, 2026-12-22 (evening):

- **Done: several servers on one machine, one SQLite file.** Start each with
  `AMTHE_SHARED_DATABASE=1`. Tested with real processes
  (`sdk/python/test_shared_database_live.py`), see "What makes it safe" below.
- **Done (same night): several machines, one PostgreSQL database.** Build
  with `cargo build --release --features postgres`, then on each machine
  `AMTHE_DATABASE_URL=postgres://...` and `AMTHE_SHARED_DATABASE=1`. See
  "Several machines (PostgreSQL)" below. SQLite on a network file system is
  still not supported: its locks are not reliable there.

The sections "Size of the work" to "Found by experiment" are the plan as
written before the work; they are kept for the record.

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

What several servers needed, in order of risk, from this experiment, and
what was done the same day:
1. the audit chain head read and written in one database transaction, not
   kept in memory: **done** (`AdnStore::append_audit`);
2. the agent registry read from the database: **done** (reloaded when
   the registry changed: version bumped by a trigger on `agents`, 2026-12-23);
3. the per-process caches: **checked**. `authors_cache` maps a stored
   message hash to its verified author; a stored message never changes, so
   it stays true for every server. The knowledge-base entity cache holds
   answers from an outside service, not from the database.

## What makes it safe (several servers, one SQLite file)

| Shared state | How | Test (`test_shared_database_live.py`) |
|---|---|---|
| Audit chain | Each new entry: `BEGIN IMMEDIATE`, read the entries other servers wrote after the known head, check each link, append, write, commit. An entry that cannot be written closes the connection: no answer for a missing entry. | 128 requests from 16 processes on two servers: one unbroken chain, every decision in it |
| Cumulative caps | Read the totals, decide and record the amount in one write transaction (`AdnStore::write_tx`); no transaction, no token (`store_busy`). Without it, 16 tokens passed a cap of 15 (shown by mutation). | exactly 15 tokens out of 128 requests |
| Single use of a token | `UPDATE ... WHERE used_at IS NULL`, atomic | one token presented to both servers at once: one run |
| Single-use mandate | `UPDATE ... uses_left > 0`, atomic | 12 processes, one mandate: one token |
| Agent keys | Registry reloaded when another server wrote; revocations read from the database | key revoked and replaced on A: B refuses the old key, accepts the new one |
| Emergency stop, rules, approvals | Read from the database for each decision | stop set on A: B refuses at once |
| Exclusive and shared servers | A shared server takes a shared lock, a normal one an exclusive lock: they never run together | `test_exclusive_and_shared_servers_never_mix` |

Limits: the per-minute anomaly and alert counters
(`AMTHE_ANOMALY_MAX_PER_MIN`, `AMTHE_ALERT_DENIALS_PER_MIN`) count per
server. Every decision takes the database write lock, so two servers do not
decide faster than one; they give a second process to keep answering if
one stops.

Guards are ready for several servers with different keys: since 2026-12-22,
every SDK's guard accepts several server public keys, separated by commas or
spaces (`conformance/vectors.json`, `server_keys`).

## Several machines (PostgreSQL)

### How it is built

The plan said "a `Store` trait over `AdnStore`". It was done one level
lower, and smaller: `src/db.rs` is the database connection (`db::Conn`),
SQLite or PostgreSQL. `AdnStore` keeps its 190 methods and its SQL, written
once in the SQLite dialect; for PostgreSQL each statement is translated once
and cached (`db::pg::translate`):

- `?N` to `$N`; `INTEGER`, `REAL`, `BLOB` to `BIGINT`, `DOUBLE PRECISION`,
  `BYTEA`; `AUTOINCREMENT` to an identity column;
- `INSERT OR IGNORE` to `ON CONFLICT DO NOTHING`; `INSERT OR REPLACE` to
  `ON CONFLICT (<primary key>) DO UPDATE`;
- `LIKE` to `ILIKE` (SQLite's `LIKE` ignores case); `IS ?` to
  `IS NOT DISTINCT FROM`; the one trigger to a PL/pgSQL function;
- values go through rusqlite's own types, so a column reads the same way on
  both (an integer read as `bool`, a `SUM` read as `i64`).

Three statements were rewritten in the source so both databases read them
the same way (`MAX(a, b)`, `SUM(x IS NOT ?)` and an untyped `? IS NULL`).

Transactions: `BEGIN` also takes a PostgreSQL advisory lock
(`pg_advisory_xact_lock`), so there is one writer at a time across all
servers, as with SQLite's write lock. A lock not obtained within 5 seconds
(`lock_timeout`) is a refusal, never an endless wait. Inside a transaction,
each statement runs in a savepoint: an error undoes that statement only, as
in SQLite.

### What the servers share and how it was tested

The same as for SQLite (table above), with the same tests run against
PostgreSQL and two server directories standing for two machines
(`test_shared_database_live.py`, backend `postgres`): exactly 15 tokens out
of 128 racing requests on a cap of 15, one unbroken audit chain, one run for
one token, one token for one single-use mandate, a key replaced on A refused
on B, an emergency stop set on A applied on B.

The whole Rust suite (831 tests) also runs against PostgreSQL:
`AMTHE_TEST_PG_URL=postgres://... cargo test --features postgres` opens each
test database as its own PostgreSQL schema. Three tests that open the SQLite
file themselves are skipped there; the audit tampering tests write to
PostgreSQL directly instead. CI runs both (job `postgres`).

### Measured (2026-12-23)

`scripts/bench_multi_server.py`, release build, 8 clients (separate
processes, one agent each), 10 seconds per line, servers and database on
the same 4-core container. Each decision writes a signed audit entry.

| Database | Servers | Decisions/s | Median | p95 |
|---|---|---|---|---|
| SQLite | 1 | 483 | 16 ms | 21 ms |
| SQLite | 2 | 433 | 9 ms | 63 ms |
| SQLite | 4 | 455 | 5 ms | 83 ms |
| PostgreSQL 16 | 1 | 240 | 33 ms | 40 ms |
| PostgreSQL 16 | 2 | 333 | 24 ms | 29 ms |
| PostgreSQL 16 | 4 | 370 | 21 ms | 28 ms |

Read it as: one write at a time across all servers, so SQLite gains nothing
from more servers on one machine; PostgreSQL gains while the servers' own
work (signatures, rules) is the bottleneck, here up to 4 servers. On real
machines, the network to PostgreSQL adds its round trips.

With the network in between (2026-12-23, `scripts/latency_proxy.py` adds a
delay each way between the servers and PostgreSQL; release build, 8
clients). Decisions per second:

| Round trip to PostgreSQL | 1 server | 2 servers | 4 servers |
|---|---|---|---|
| 2 ms | 14.6 | 25.7 | 43.9 |
| 10 ms | 4.1 | 7.4 | 12.8 |
| 40 ms | 1.6 | 2.4 | 3.8 |

On 2026-12-23, a decision made about 30 round trips to PostgreSQL, one
after the other, on the server's one connection; 8 of them held the write
lock shared by all servers (about 6 and 4 since 2026-12-25, below). So:

- one server: about 30 round trips per decision;
- all servers together: at most one decision per 8 round trips, whatever
  the number of servers or connections (about 12 per second with a 10 ms
  round trip). More connections per server would not lift that ceiling;
  fewer round trips under the lock do.

Done on 2026-12-23: statements in a transaction go with their savepoint
(pipelined), BEGIN and the lock go with the first statement, and catching
up the audit chain is one query instead of two. From 10 to 8 round trips
under the lock; with four servers, 15 to 27 % more decisions with a round
trip, about the same without (main and this change measured one after the
other: 207 and 207 with one server, 331 and 380 with four).

The revoked keys are read once per authorization request for the rules,
the request context and the entities (were read up to three times), never
kept from one request to the next: one server, 243 decisions per second
instead of 225 without latency.

Done on 2026-12-25, about half the round trips (measured with the
PostgreSQL statement log, one decision):

- Writes whose result nobody waits for (`Conn::execute_deferred`: the
  authorization, the stored message, the dashboard decision) are sent with
  the next statement or with the COMMIT, in the same send. If one is
  refused, the COMMIT fails and nothing of the transaction is written
  (test `a_refused_deferred_write_cancels_the_whole_transaction`). Under
  the lock: 8 to 4 round trips.
- The rules, the revoked keys and the emergency stops are kept in memory.
  Triggers (PL/pgSQL `amthe_version_bump`, SQLite triggers) raise a version
  per table on every write, from any server; the server reads all versions
  in one query at the start of each message (the query it already made for
  the agent registry). A kept read is served only if its table's version
  is the one just read, that read is less than 250 ms old, and this server
  wrote nothing to those tables since. Otherwise it is read again, as
  before. Tests: `kept_reads_see_writes_from_another_process_at_the_next_message`,
  `test_a_rule_written_on_one_server_is_enforced_at_once_on_the_other`.
  Outside the lock: 11 to 7 round trips.

Decisions per second after this change (same bench, 8 clients):

| Round trip to PostgreSQL | 1 server | 2 servers | 4 servers |
|---|---|---|---|
| 2 ms | 30.5 (was 14.6) | 53.8 (25.7) | 91.0 (43.9) |
| 10 ms | 7.8 (4.1) | 15.2 (7.4) | 26.9 (12.8) |
| 40 ms | 2.3 (1.6) | 3.3 (2.4) | 6.9 (3.8) |

Then, the same day, the reads at the start of a message and the token
write (7 to 2 round trips outside the lock):

- `AdnStore::prefetch_for_message` sends, in one go, the catch-up of the
  audit chain, the versions, and for the sender its federation expiry, its
  receipt and its open step for the request. Each method then takes its
  result as is (`Conn::prefetch`: same query, same values, outside a
  transaction, within 100 ms, nothing written by this process since);
  otherwise it reads again, as before. Test
  `prefetched_reads_are_dropped_after_a_write` (fails with either guard
  removed).
- The issued token, its signature fingerprint and its arguments are one
  write instead of three (`record_issued_token_signed`).

| Round trip to PostgreSQL | 1 server | 2 servers | 4 servers |
|---|---|---|---|
| same machine | 299 | | 520 |
| 2 ms | 37.2 (30.5) | 72.8 (53.8) | 116.3 (91.0) |
| 10 ms | 7.6 (7.8) | 20.1 (15.2) | 35.1 (26.9) |
| 40 ms | 2.5 (2.3) | 4.9 (3.3) | 9.6 (6.9) |

One busy server gains little: with 8 clients, the other requests write in
between, and a read made in advance is then dropped and made again.

**Put PostgreSQL in the same data centre as the servers (well under 1 ms
round trip).**

All the guarantees hold with a 10 ms round trip: the whole of
`test_shared_database_live.py` passes through the relay.

Flood (`scripts/flood_rate_tables.py`, 20 addresses, 60 s): `rate_events`
keeps at most limit + 1 rows per agent and minute, deleted after 10
minutes; `rate_alerts` keeps one hour.

Agent registry: a server reloads it only when it changed (a trigger on
`agents` bumps `registry_version`). Before, any write by another server
reloaded it, so with 2 servers almost every message did. With 2,000
registered agents, 2 servers on PostgreSQL: 138 decisions/s before, 313
after (`--idle-agents 2000`).

### Setting it up

1. One PostgreSQL database. `AMTHE_DATABASE_SCHEMA=<name>` gives the servers
   their own schema in it (created if missing).
2. Start the first server once (`AMTHE_DATABASE_URL=postgres://...`). It
   creates `amthe_adn.db.server_key` and its audit marker
   `amthe_adn.db.server_key.audit_since` in its directory.
3. Copy those two files to every other machine. A machine with its own key,
   or with the marker but not the key, refuses to start: it would write
   entries the others cannot verify (tested).
4. Start every server with `AMTHE_SHARED_DATABASE=1`. Without it, a server
   takes the database alone (PostgreSQL session lock), and a second one
   refuses to start. A server that dies loses its lock with its session.
5. TLS: a database on another machine needs `AMTHE_DATABASE_CA=<ca.pem>`
   (and `AMTHE_DATABASE_CERT`/`AMTHE_DATABASE_KEY` if PostgreSQL asks for a
   client certificate). Without a CA the server refuses to connect, because
   rules, tokens and the audit trail would travel in clear.
   `AMTHE_DATABASE_INSECURE=1` allows it on a private network, knowingly.

### Limits

- The operator's stop file (`<db>.emergency_stop`) is per machine. A stop
  for all machines is the signed one (`emergency_stop` message), which is
  in the database.
- Per-minute counters (`AMTHE_ANOMALY_MAX_PER_MIN`,
  `AMTHE_ALERT_DENIALS_PER_MIN`) are in the database since 2026-12-23: all
  servers count together, and a burst of denials spread over servers gives
  one alert, not one per server (tested). The 60-second window follows
  each server's clock: keep the machines on NTP.
- `amthe-replica` and `snapshot_to` (`VACUUM INTO`) are SQLite only; with
  PostgreSQL, use PostgreSQL's own backups and replication.
- Every decision takes the one write lock for part of its work: more
  servers add decisions per second up to that lock's ceiling (about 8
  round trips per decision; numbers above).
- Tested against PostgreSQL 15, 16 and 17 (CI runs all three).
- PostgreSQL restarting: each server reconnects before its next query and
  takes its lock again; requests during the outage are refused, never
  answered without their audit entry (tested, also during a race on a
  cumulative cap). A server whose exclusive lock was taken by another
  server during the outage stops (exit code 3).

## Until then (SQLite)

- Several servers on one machine with `AMTHE_SHARED_DATABASE=1`, or one
  server; `amthe-replica` for a verified copy on another machine.
- `AMTHE_SQLITE_SYNC=normal` trades the last decisions on a power cut for
  throughput (about 750 to 800 per second).
