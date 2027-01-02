#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""What check.py talks to, for the Python SDK. Write the same few lines around your own implementation."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk" / "python"))
from amthe_compact import CompactError  # noqa: E402
from amthe_tree2 import decode_tree_v2, encode_tree_v2  # noqa: E402

for line in sys.stdin:
    q = json.loads(line)
    try:
        if "read" in q:
            answer = {"data": decode_tree_v2(q["read"], lenient=q.get("lenient", False))}
        else:
            answer = {"text": encode_tree_v2(q["write"], q["level"])}
    except CompactError as e:
        answer = {"error": str(e)}
    print(json.dumps(answer))
