"""Differentiel Lean / Datalog / Python des etiquettes de confiance (v0.8).

`formal/AmtheMath.lean` est verifie par le noyau de Lean (CI : formal.yml).
Ses theoremes portent sur `meets`. Ce test verifie que ce `meets` est bien
celui des deux verificateurs : pour chaque scenario des tests de
comprehension et des messages mutes au hasard, le graphe construit par le
verificateur Datalog est envoye a l'executable Lean, et le niveau de chaque
fait (agent, politique) doit etre le meme dans Lean, Datalog et Python.

Necessite `lean` dans le PATH (sinon le test est saute).
"""
from __future__ import annotations

import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "sdk" / "python"))
sys.path.insert(0, str(ROOT / "conformance" / "math"))

import amthe_math as m
import amthe_math_datalog as d
import differential

LEAN = shutil.which("lean")
LEVELS = ("agent", "politique")
RANK = {"agent": 1, "politique": 2}


def tri(v) -> str:
    if v is True:
        return "t"
    if v is False:
        return "f"
    return "u"


def export(ck: d.Checker):
    """Le graphe du Checker au format de l'executable Lean."""
    e = ck.e
    nodes = sorted(ck.nodes, key=repr)
    idx = {n: i for i, n in enumerate(nodes)}
    srcs = sorted(ck.sources, key=str)
    sidx = {s: i for i, s in enumerate(srcs)}

    def one(pred, n):
        return {t[1] for t in e.get(pred, ()) if t[0] == n}

    out = []
    for n in nodes:
        src = one("src", n)
        rep = one("replay", n)
        assert len(src) <= 1 and len(rep) <= 1
        s = next(iter(src), None)
        a = next(iter(rep), None)
        genre = ck.sources[s].get("genre") if s is not None else None
        flags = [(n,) in e.get(p, ()) for p in ("deleted", "external", "insu")]
        out.append("node " + " ".join(str(int(x)) for x in flags + [
            s is not None, (n,) in e.get("covered", ()),
        ]) + f" {RANK.get(genre, 0)} {sidx.get(s, 0)} {int((n,) in e.get('inferred', ()))}"
                   f" {int(a is not None)} {sidx.get(a, 0)}")
        prem = sorted(idx[p] for p in one("prem", n))
        edges = sorted(idx[p] for p in one("ledge", n))
        out.append("prem " + " ".join(map(str, prem)))
        out.append("edge " + " ".join(map(str, edges)))
    for s in srcs:
        out.append(f"sig {sidx[s]} {tri(ck.sig[s])}")
    return nodes, out


def cases(fuzz: int, seed: int):
    base = list(differential.cases())
    yield from base
    rng = random.Random(seed)
    for i in range(fuzz):
        name, s, s2, kw = rng.choice(base)
        s, s2, kw = differential.mutate(rng, s, s2, kw)
        yield f"fuzz{i}<{name}", s, s2, kw


def build(fuzz=0, seed=1):
    jobs, stdin = [], []
    for name, s, s2, kw in cases(fuzz, seed):
        try:
            ms, ms2 = m.parse(s), m.parse(s2)
        except m.MathError:
            continue
        sig, ex, now = kw.get("signatures"), kw.get("executions"), kw.get("now")
        ck = d.check(ms, ms2, signatures=sig, executions=ex, now=now)
        nodes, lines = export(ck)
        jobs.append((name, ck, m._Ctx(ms, ms2, sig, ex, now), nodes))
        stdin += [*lines, "fin"]
    return jobs, "\n".join(stdin) + "\n"


def run(fuzz=0, seed=1, inject=None):
    jobs, stdin = build(fuzz, seed)
    if inject is not None:
        stdin = inject(stdin)
    out = subprocess.run([LEAN, "--run", str(HERE / "AmtheMath.lean")], input=stdin,
                         capture_output=True, text=True, check=True, timeout=1800).stdout
    blocks = out.split("fin\n")
    bad = []
    for (name, ck, ctx, nodes), block in zip(jobs, blocks):
        got = {}
        for line in block.splitlines():
            i, lv, v = line.split()
            got[(int(i), lv)] = v
        for i, n in enumerate(nodes):
            doc = "S2" if n[0] == "U" else n[0]
            f = (ctx.s if doc == "S" else ctx.s2).fact(n[1])
            for lv in LEVELS:
                dl = tri(ck.meets(n, lv))
                py = tri(m.meets(ctx, m._Ref(f, doc), lv))
                ln = got.get((i, lv))
                if not (dl == py == ln):
                    bad.append((name, n, lv, ln, dl, py))
    return len(jobs), bad


@pytest.mark.skipif(LEAN is None, reason="lean absent du PATH")
def test_lean_meets_equals_both_verifiers_on_all_scenarios():
    n, bad = run()
    assert n >= 100
    assert not bad, bad[:10]


@pytest.mark.skipif(LEAN is None, reason="lean absent du PATH")
def test_harness_detects_a_wrong_model():
    # Le banc n'est utile que s'il voit une difference : sans les
    # dependances (de=, relations), Lean doit etre en desaccord.
    import re
    _n, bad = run(inject=lambda text: re.sub(r"^edge .*$", "edge", text, flags=re.MULTILINE))
    assert len(bad) > 20


@pytest.mark.skipif(LEAN is None, reason="lean absent du PATH")
def test_lean_meets_equals_both_verifiers_on_mutations():
    n, bad = run(fuzz=300, seed=7)
    assert n >= 300
    assert not bad, bad[:10]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuzz", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    n, bad = run(a.fuzz, a.seed)
    for b in bad[:20]:
        print("  ", b)
    print(f"{n} cas, {len(bad)} desaccords (Lean / Datalog / Python)")
