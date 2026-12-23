#!/usr/bin/env python3
"""
Debit de decisions avec 1, 2 ou 4 serveurs sur une meme base (2026-12-23).

    cargo build --release --features postgres --bin amthe_parser
    AMTHE_TEST_PG_URL=postgres://... python3 scripts/bench_multi_server.py

Pour chaque base (SQLite, et PostgreSQL si AMTHE_TEST_PG_URL est donnee) et
chaque nombre de serveurs : N clients (processus) demandent des autorisations
pendant D secondes, repartis sur les serveurs ; chaque client est un agent
distinct avec une regle MAY. Chaque decision ecrit une entree d'audit signee :
c'est le cout mesure. Resultat : decisions par seconde et latence mediane.
"""
import argparse
import json
import os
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
import json, sys, time
sys.path.insert(0, sys.argv[1])
from amthe_llm_agent import AmtheAgent
a = AmtheAgent(sys.argv[2], port=int(sys.argv[3]), keyfile=sys.argv[4])
end = time.monotonic() + float(sys.argv[5])
lat, errors = [], 0
while time.monotonic() < end:
    t = time.monotonic()
    try:
        a.authorize("read", bind_key=False)
        lat.append(time.monotonic() - t)
    except Exception:
        errors += 1
print(json.dumps({"ok": len(lat), "errors": errors, "lat": lat}))
"""


def run(backend, servers, clients, seconds, extra_agents=0):
    cl = live.Cluster(backend, Path(tempfile.mkdtemp(prefix="amthe_bench_")))
    extra = dict(AMTHE_RATE_LIMIT_PER_IP_PER_MIN="1000000", AMTHE_REGISTER_NEW_PER_MIN="1000000", RUST_LOG="warn")
    procs, ports = [], []
    try:
        for i in range(servers):
            p, port, up = cl.start("ab"[min(i, 1)] if backend == "postgres" else "a", **extra)
            procs.append(p)
            ports.append(port)
            assert up, f"serveur {i} non demarre"
        owner = live.agent(cl, "owner_b", ports[0])
        assert owner.register()
        # Agents en plus, inactifs : un registre de taille realiste.
        code = ("import sys\nfrom amthe_llm_agent import AmtheAgent\n"
                "for i in range(int(sys.argv[2])):\n"
                "    n = f'idle_{sys.argv[3]}_{i}'\n"
                "    AmtheAgent(n, port=int(sys.argv[1]), keyfile=f'{sys.argv[4]}/{n}.key').register()\n")
        fillers = [subprocess.Popen([sys.executable, "-c", code, str(ports[0]), str(extra_agents // 8), str(k),
                                     str(cl.root / "keys")],
                                    cwd=SDK, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for k in range(8)]
        for f in fillers:
            f.wait(timeout=600)
        names = [f"bot_{uuid.uuid4().hex[:6]}" for _ in range(clients)]
        for n in names:
            assert live.agent(cl, n, ports[0]).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": n, "object": "read", "modality": "MAY"}
                                        for n in names])
        for i, n in enumerate(names):  # chaque serveur connait chaque agent
            live.agent(cl, n, ports[i % servers]).authorize("read", bind_key=False)
        workers = [subprocess.Popen([sys.executable, "-c", CLIENT, str(SDK), n, str(ports[i % servers]),
                                     str(cl.root / "keys" / f"{n}.key"), str(seconds)],
                                    stdout=subprocess.PIPE, text=True) for i, n in enumerate(names)]
        results = [json.loads(w.communicate(timeout=seconds + 120)[0]) for w in workers]
    finally:
        live.stop(*procs)
    lat = sorted(x for r in results for x in r["lat"])
    ok = sum(r["ok"] for r in results)
    return {
        "backend": backend, "servers": servers, "clients": clients,
        "decisions_per_s": round(ok / seconds, 1),
        "median_ms": round(1000 * lat[len(lat) // 2], 1) if lat else None,
        "p95_ms": round(1000 * lat[int(len(lat) * 0.95)], 1) if lat else None,
        "errors": sum(r["errors"] for r in results), "idle_agents": extra_agents,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clients", type=int, default=8)
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--idle-agents", type=int, default=0, help="agents enregistres en plus, inactifs")
    ap.add_argument("--only", choices=["sqlite", "postgres"])
    ap.add_argument("--servers", default="1,2,4")
    ap.add_argument("--binary", default=str(ROOT / "target" / "release" / "amthe_parser"))
    args = ap.parse_args()
    live.BINARY = Path(args.binary)
    backends = ["sqlite"] + (["postgres"] if live.PG_URL else [])
    if args.only:
        backends = [args.only]
    out = []
    for b in backends:
        for n in map(int, args.servers.split(",")):
            r = run(b, n, args.clients, args.seconds, args.idle_agents)
            print(json.dumps(r), flush=True)
            out.append(r)
    return out


if __name__ == "__main__":
    main()
