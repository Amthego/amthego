#!/usr/bin/env python3
"""
Taille des compteurs par minute sous un flot de demandes refusees
(2026-12-23, red team 3). Un serveur (SQLite), AMTHE_ALERT_DENIALS_PER_MIN
et AMTHE_ANOMALY_MAX_PER_MIN actifs, N agents qui envoient des demandes
refusees depuis N adresses de bouclage differentes (127.0.0.2, ...) pendant
D secondes, avec la limite de debit par adresse par defaut. Mesure les lignes
de `rate_events` et `rate_alerts` et la taille du fichier.

    cargo build --bin amthe_parser
    python3 scripts/flood_rate_tables.py --addresses 20 --seconds 60
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SDK = ROOT / "sdk" / "python"
sys.path.insert(0, str(SDK))
import test_shared_database_live as live  # noqa: E402

CLIENT = r"""
import socket, sys, time
src = sys.argv[5]
orig = socket.create_connection
def bound(addr, timeout=None, source_address=None, **kw):
    return orig(addr, timeout, source_address=(src, 0), **kw)
socket.create_connection = bound
sys.path.insert(0, sys.argv[1])
from amthe_llm_agent import AmtheAgent
a = AmtheAgent(sys.argv[2], port=int(sys.argv[3]), keyfile=sys.argv[4])
end, sent = time.monotonic() + float(sys.argv[6]), 0
while time.monotonic() < end:
    try:
        a.authorize("wipe_disk", bind_key=False)
    except Exception:
        pass
    sent += 1
print(sent)
"""


def counts(db):
    c = sqlite3.connect(db)
    try:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("rate_events", "rate_alerts")}
    finally:
        c.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--addresses", type=int, default=20)
    ap.add_argument("--seconds", type=float, default=60)
    args = ap.parse_args()
    cl = live.Cluster("sqlite", Path(tempfile.mkdtemp(prefix="amthe_flood_")))
    p, port, up = cl.start("a", shared=False, AMTHE_ALERT_DENIALS_PER_MIN="5",
                           AMTHE_ANOMALY_MAX_PER_MIN="100000", AMTHE_REGISTER_NEW_PER_MIN="100000")
    assert up
    db = cl.root / "amthe_adn.db"
    try:
        names = [f"flood_{uuid.uuid4().hex[:6]}" for _ in range(args.addresses)]
        for n in names:
            assert live.agent(cl, n, port).register()
        size0 = db.stat().st_size
        procs = [subprocess.Popen([sys.executable, "-c", CLIENT, str(SDK), n, str(port),
                                   str(cl.root / "keys" / f"{n}.key"), f"127.0.0.{i + 2}", str(args.seconds)],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                 for i, n in enumerate(names)]
        sent = sum(int(pr.communicate(timeout=args.seconds + 120)[0].strip() or 0) for pr in procs)
        c = counts(db)
        wal = Path(str(db) + "-wal")
        print(json.dumps({
            "addresses": args.addresses, "seconds": args.seconds, "requests_sent": sent,
            **c, "db_bytes_before": size0, "db_bytes_after": db.stat().st_size,
            "wal_bytes": wal.stat().st_size if wal.exists() else 0,
        }))
    finally:
        live.stop(p)


if __name__ == "__main__":
    main()
