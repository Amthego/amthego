"""Lecteur Python : read.py args|amt < corpus (une ligne JSON par cas)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "sdk", "python"))
from amthe_guard import _decimal, args_sha256, strict_json_loads  # noqa: E402

out = []
for line in sys.stdin:
    case = json.loads(line)
    if sys.argv[1] == "amt":
        x, y = _decimal(case[0]), _decimal(case[1])
        out.append("eq" if x is not None and y is not None and x == y else "ne")
        continue
    try:
        out.append(args_sha256(strict_json_loads(case)))
    except Exception:
        out.append("ERR")
sys.stdout.write("\n".join(out) + "\n")
