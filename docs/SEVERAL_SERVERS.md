# Several servers

One Amthego server is enough for most uses. Run several when one machine
going down must not stop your agents, or when one server cannot keep up.
All servers then share one database: one audit trail, and caps, single-use
tokens, mandates, emergency stops and per-minute limits hold across all of
them.

Two ways:

| | Several servers on one machine | Several machines |
|---|---|---|
| Database | one SQLite file | one PostgreSQL (15, 16 or 17) |
| Server binary | the released `amthe_parser` | built with `--features postgres` |
| Setting | `AMTHE_SHARED_DATABASE=1` | `AMTHE_SHARED_DATABASE=1` and `AMTHE_DATABASE_URL` |

Without `AMTHE_SHARED_DATABASE=1`, a server takes its database alone and a
second server on the same database refuses to start. This is on purpose: a
second server started by mistake would write decisions the first one does
not see.

## Several servers on one machine (SQLite)

Start each server in the same directory (the one holding `amthe_adn.db`),
each on its own port:

```bash
AMTHE_SHARED_DATABASE=1 AMTHE_PORT=5050 AMTHE_REST_PORT=8080 ./amthe_parser &
AMTHE_SHARED_DATABASE=1 AMTHE_PORT=5051 AMTHE_REST_PORT=8081 ./amthe_parser &
```

Put a load balancer, or your agents' configuration, in front of the ports.
Every setting other than the ports must be the same on every server.

Do not put the SQLite file on a network file system (NFS, SMB): its locks
are not reliable there. For several machines, use PostgreSQL.

## Several machines (PostgreSQL)

The released binaries and the Docker image do not include PostgreSQL. Build
the server once from the repository:

```bash
cargo build --release --features postgres --bin amthe_parser
```

Then:

1. **One PostgreSQL database**, reachable from every machine. Optionally,
   `AMTHE_DATABASE_SCHEMA=<name>` puts the server's tables in their own
   schema (created if missing).
2. **Start the first server once**, alone, to create the server's key:

   ```bash
   AMTHE_DATABASE_URL=postgres://amthe@db.internal/amthe \
   AMTHE_DATABASE_CA=/etc/amthe/db-ca.pem ./amthe_parser
   ```

   It writes `amthe_adn.db.server_key` and `amthe_adn.db.server_key.audit_since`
   in its working directory. Stop it.
3. **Copy those two files to every other machine**, in the server's working
   directory. They sign the audit trail: a machine with another key, or with
   the marker but not the key, refuses to start, because it would write
   entries the others cannot verify. Keep them as secret as any private key.
4. **Start every server with `AMTHE_SHARED_DATABASE=1`**, plus the same
   `AMTHE_DATABASE_URL`, `AMTHE_DATABASE_CA` and other settings.

### TLS

Rules, tokens and the audit trail travel between the servers and
PostgreSQL. A database on another host needs `AMTHE_DATABASE_CA=<ca.pem>`,
the authority that signed PostgreSQL's certificate; without it the server
refuses to connect. Add `AMTHE_DATABASE_CERT` and `AMTHE_DATABASE_KEY` if
PostgreSQL asks for a client certificate. `AMTHE_DATABASE_INSECURE=1`
allows a connection in clear, for a private network, knowingly.

### Keep PostgreSQL close to the servers

Every decision goes to PostgreSQL about 11 times, one after the other, and
4 of those hold a write lock shared by all servers. So the round trip time
between the servers and PostgreSQL sets the throughput. Measured with 8
clients (decisions per second, `scripts/bench_multi_server.py` through
`scripts/latency_proxy.py`, 2026-12-25):

| Round trip to PostgreSQL | 1 server | 2 servers | 4 servers |
|---|---|---|---|
| same machine | about 230 to 250 | | about 340 to 380 |
| 2 ms | 30.5 | 53.8 | 91.0 |
| 10 ms | 7.8 | 15.2 | 26.9 |
| 40 ms | 2.3 | 3.3 | 6.9 |

Put PostgreSQL in the same data centre as the servers, well under 1 ms
away. With a 10 ms round trip, all servers together stay under about 25
decisions per second, however many there are. The numbers and how they
were measured are in [MULTI_SERVER_PLAN.md](MULTI_SERVER_PLAN.md).

### When PostgreSQL restarts or is unreachable

- Requests during the outage are refused (`store_busy` or `store_error`).
  A token is never issued without its audit entry.
- Each server reconnects by itself before its next request and takes its
  lock again; nothing to restart.
- A server started without `AMTHE_SHARED_DATABASE=1` whose lock was taken
  by another server during the outage stops, with exit code 3. Restart it
  once the other one is gone.
- A busy database never stops an agent: the per-minute limits do not count
  a request the database could not record.

### Backups

`amthe-replica` and `snapshot_to` work with SQLite only. With PostgreSQL,
use PostgreSQL's own backups and replication.

## Limits

- The operator's stop file (`amthe_adn.db.emergency_stop`) acts on one
  machine. To stop every server, send the signed `emergency_stop` message:
  it is in the database.
- Per-minute limits (`AMTHE_ANOMALY_MAX_PER_MIN`,
  `AMTHE_ALERT_DENIALS_PER_MIN`) count across all servers, over 60 seconds
  of each server's clock: keep the machines on NTP.
- Tested with real processes on one machine (two directories stand for two
  machines), on PostgreSQL 15, 16 and 17 in CI, and through a relay that
  adds network delay. Not yet tested on separate physical machines.

## Tests and reports

- `sdk/python/test_shared_database_live.py`: two real servers on one
  database, SQLite and PostgreSQL (caps, single use, audit chain, key
  changes, restarts of PostgreSQL).
- `cargo test --features postgres` with `AMTHE_TEST_PG_URL=postgres://...`:
  the whole Rust suite on PostgreSQL.
- Red team reports: [RED_TEAM_2026-12-22_MULTI.md](RED_TEAM_2026-12-22_MULTI.md),
  [RED_TEAM_2026-12-22_ROUND2.md](RED_TEAM_2026-12-22_ROUND2.md),
  [RED_TEAM_2026-12-23.md](RED_TEAM_2026-12-23.md).
- Every setting: [REFERENCE.md](REFERENCE.md).
