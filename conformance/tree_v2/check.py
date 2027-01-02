#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Checks an implementation of the Amthe tree, version 2, as a black box: any language, no SDK to read.

    python3 conformance/tree_v2/check.py [--write] program [argument ...]

The program reads one JSON object per line on its standard input, and answers each with one line of JSON:

    {"read": "@a[1] x\\n7"}                     -> {"data": {"a": [{"x": 7}]}}   or   {"error": "why it is refused"}
    {"read": "@a[2] x\\n7", "lenient": true}    -> the same, with the lenient reading of section 7
    {"write": {"a": 1}, "level": "columns"}    -> {"text": "@ a=1"}             only with --write

It ends at the end of its input. An example: conformance/tree_v2/adapter.py (the Python SDK)."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEVELS = ("names", "columns", "max")


def exact(v):
    return json.dumps(v, sort_keys=True)


def loose(v):
    """1.0 as 1: JavaScript has a single type of number."""
    if isinstance(v, dict):
        return {k: loose(x) for k, x in v.items()}
    if isinstance(v, list):
        return [loose(x) for x in v]
    return int(v) if isinstance(v, float) and v.is_integer() else v


def ask(command, asked):
    """Every question at once: the program starts only once."""
    run = subprocess.run(command, input="".join(json.dumps(q) + "\n" for q in asked), capture_output=True, text=True,
                         encoding="utf-8", timeout=600)
    lines = [x for x in run.stdout.split("\n") if x.strip()]                 # not splitlines(): U+2028 is not the end of a line
    if run.returncode or len(lines) != len(asked):
        sys.exit(f"{len(lines)} answers to {len(asked)} questions, exit code {run.returncode}\n{run.stderr[-2000:]}")
    answers = []
    for line in lines:
        try:
            answers.append(json.loads(line))
        except ValueError as e:
            sys.exit(f"an answer is not JSON ({e}): {line[:300]}")
    return answers


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--write", action="store_true", help="check what the program writes too")
    p.add_argument("--vectors", default=HERE / "vectors.json", help="other vectors (scripts/make_tree_v2_vectors.py)")
    p.add_argument("command", nargs=argparse.REMAINDER)
    args = p.parse_args()
    if not args.command:
        p.error("which program?")
    vectors = json.loads(Path(args.vectors).read_text(encoding="utf-8"))

    asked, wanted = [], []                                    # wanted: (what, text, data or None if it must be refused)
    for c in vectors["encode"]:
        for level in LEVELS:
            asked.append({"read": c[level]})
            wanted.append(("read", c[level], [c["data"]]))
    for c in vectors["decode"]:
        for what, name in (("read", "data"), ("read, lenient", "lenient")):
            asked.append({"read": c["text"], **({"lenient": True} if name == "lenient" else {})})
            wanted.append((what, c["text"], [c[name]] if name in c else None))
    bad, types = [], 0
    for (what, text, want), got in zip(wanted, ask(args.command, asked)):
        if want is None:
            if "data" in got:
                bad.append((what, text, "must be refused", got["data"]))
        elif "data" not in got:
            bad.append((what, text, want[0], got))
        elif exact(loose(got["data"])) != exact(loose(want[0])):
            bad.append((what, text, want[0], got["data"]))
        else:
            types += exact(got["data"]) != exact(want[0])
    print(f"reader: {len(asked) - len(bad)} of {len(asked)} texts read or refused as they must be")
    print("numbers: 1 and 1.0 are " + (f"the same number here ({types} texts)" if types else "kept apart"))

    if args.write:
        sys.path.insert(0, str(HERE.parents[1] / "sdk" / "python"))
        from amthe_compact import CompactError
        from amthe_tree2 import decode_tree_v2
        jobs = [(c, level) for c in vectors["encode"] for level in LEVELS]
        same, wrong = 0, []
        for (c, level), got in zip(jobs, ask(args.command, [{"write": c["data"], "level": level} for c, level in jobs])):
            text = got.get("text")
            try:
                back = decode_tree_v2(text) if isinstance(text, str) else got
            except CompactError as e:
                back = str(e)
            if exact(loose(back)) != exact(loose(c["data"])):
                wrong.append(("write, " + level, text, c["data"], back))
            same += text == c[level]
        print(f"writer: {len(jobs) - len(wrong)} of {len(jobs)} documents written without loss, {same} with the text of the SDKs")
        bad += wrong
    for what, text, want, got in bad[:5]:
        print(f"\n--- {what}\n{text}\nexpected: {json.dumps(want)[:600]}\ngot:      {json.dumps(got)[:600]}")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
