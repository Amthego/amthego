"""Garde Python du test entre langues : guard.py REQUETE_JSON -> verdict.
REQUETE : {"store": fichier SQLite, "now", "server_key", "token", "op": "run"|"forget"}."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "sdk", "python"))
from amthe_guard import AmtheGuard, AuthorizationToken, Unauthorized  # noqa: E402

r = json.loads(sys.argv[1])
g = AmtheGuard(r["server_key"], clock=lambda: r["now"], skew=5, replay_db=r["store"],
               require_proof=False, require_args=False)
t = AuthorizationToken(**r["token"])
if r.get("op") == "forget":
    g.forget(t.agent, t.request_id)
    print("forgotten")
    sys.exit(0)
try:
    g.run(t, t.action, lambda: None, agent=t.agent, amount=t.amount)
    print("ok")
except Unauthorized as e:
    print(e.reason)
