#!/usr/bin/env bash
# TLS vers PostgreSQL, de bout en bout (2026-12-23) : une autorite jetable,
# un PostgreSQL jetable en TLS (port 55433), puis le test
# `test_postgres_tls_with_the_right_authority_only` :
# - bonne autorite : chaque connexion du serveur est chiffree (pg_stat_ssl) ;
# - autre autorite : le serveur refuse de demarrer.
# Prerequis : binaires PostgreSQL (initdb, pg_ctl), openssl, psql, et
# target/debug/amthe_parser compile avec --features postgres.
# Lance par la CI (job postgres) ; marche aussi en root (via l'utilisateur postgres).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN="$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)"
[ -x "$BIN/initdb" ] || BIN="$(pg_config --bindir)"
WORK="$(mktemp -d /var/tmp/amthe_pgtls.XXXXXX)"
PORT="${AMTHE_PG_TLS_PORT:-55433}"
chmod 755 "$WORK"
cd "$WORK"
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 2 -subj "/CN=amthe-test-ca" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj "/CN=127.0.0.1" 2>/dev/null
printf "subjectAltName=IP:127.0.0.1,DNS:localhost\n" > ext
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out server.crt -days 2 -extfile ext 2>/dev/null
openssl req -x509 -newkey rsa:2048 -nodes -keyout other.key -out other_ca.pem -days 2 -subj "/CN=other-ca" 2>/dev/null

as_pg() { if [ "$(id -u)" = 0 ]; then su postgres -c "$*"; else bash -c "$*"; fi; }
[ "$(id -u)" = 0 ] && chown -R postgres "$WORK"
as_pg "'$BIN/initdb' -D '$WORK/data' -U amthe --auth=trust -E UTF8 >/dev/null"
as_pg "cp '$WORK/server.crt' '$WORK/server.key' '$WORK/data/' && chmod 600 '$WORK/data/server.key'"
as_pg "'$BIN/pg_ctl' -D '$WORK/data' -l '$WORK/log' -w -o \"-p $PORT -k '$WORK' -c listen_addresses=127.0.0.1 -c ssl=on -c fsync=off\" start >/dev/null"
trap 'as_pg "\"$BIN/pg_ctl\" -D \"$WORK/data\" -m fast stop >/dev/null" || true; rm -rf "$WORK"' EXIT

cd "$ROOT/sdk/python"
AMTHE_TEST_PG_URL="postgres://amthe@127.0.0.1:$PORT/postgres" \
AMTHE_TEST_PG_TLS_CA="$WORK/ca.pem" AMTHE_TEST_PG_OTHER_CA="$WORK/other_ca.pem" \
  python3 -m pytest -q -p no:cacheprovider -rs test_shared_database_live.py -k "tls and postgres" \
  | tee "$WORK/pytest.out"
# Le test doit avoir tourne, pas ete saute.
grep -q "1 passed" "$WORK/pytest.out"
