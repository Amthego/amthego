"""quand= / when= : amthe_expr.py (Python) contre policy_expr.rs (Rust).

Les deux verificateurs d'AMTHE Math (amthe_math.py et amthe_math_datalog.py)
partagent amthe_expr pour lire et evaluer `quand=` : une erreur dans
amthe_expr serait la meme des deux cotes, donc invisible au banc
differentiel. Ce test la compare, expression par expression, au moteur du
serveur, ecrit a part en Rust (`amthe_parser --expr-eval`), sur des
expressions tirees au hasard (valides, et du texte casse pour le lecteur),
des valeurs piegeuses et des entites declarees, vides ou inconnues.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

import amthe_expr as x

ROOT = Path(__file__).resolve().parent.parent.parent
BINARY = ROOT / "target" / "debug" / "amthe_parser"

ATTRS = ["actif", "total", "owner", "due", "n", "note", "id", "type", "pays", "x"]
VALUES = ["true", "false", "null", "?", "unknown", "", " ", "80", "80.0", "080", "-0", "0", "1e3", ".5",
          "5.", "-12.5", "1192", "999999999999999", "1234567890123456", "2026-12-20", "2026-12-20T10:00:00Z",
          "2027-01-03", "c7", "C7", "texte avec espaces", "o'brien", "1192CAD", "fournisseur:gamma", "é",
          "  80  ", "+5", "0x10", "inf", "nan", "TRUE"]
LITS = ["true", "false", "null", "0", "1", "80", "80.5", "-3", "500", "1192", "0.1", "1e2", "'c7'", "'C7'",
        "'texte avec espaces'", "'2026-12-01'", "'2026-12-31'", "'1192CAD'", "''", "order:42",
        "fournisseur:gamma", "account:acme", "999999999999999", "'é'", "1234567890123456789"]
OPS = ["==", "!=", "<", "<=", ">", ">="]
GARBAGE = ["resource.x = 1", "(", ")", "foo == 1", "resource in 'x'", "resource.", "and", "not",
           "resource.x == 'a", "resource.x == \"a\"", "resource.x == 1 2", "context.total == 1",
           "resource.x ==", "== 1", "resource has 'x'", "principal in", "resource.x == 1,", "resource.x == [1]",
           "resource . x == 1", "RESOURCE.x == 1", "resource.x === 1", "not not", "()", "resource.1x == 1"]


def operand(rng):
    r = rng.random()
    if r < 0.35:
        return f"{rng.choice(['resource', 'principal'])}.{rng.choice(ATTRS)}"
    if r < 0.42:
        return rng.choice(["resource", "principal", "context.amount"])
    return rng.choice(LITS)


def atom(rng):
    r = rng.random()
    if r < 0.6:
        return f"{operand(rng)} {rng.choice(OPS)} {operand(rng)}"
    if r < 0.7:
        return f"{rng.choice(['resource', 'principal'])} in {rng.choice(['account:acme', 'order:42', 'group:team'])}"
    if r < 0.8:
        return f"{rng.choice(['resource', 'principal'])} has {rng.choice(ATTRS)}"
    return operand(rng)


def expr(rng, d=0):
    r = rng.random()
    if d > 4 or r < 0.4:
        return atom(rng)
    if r < 0.55:
        return f"not {expr(rng, d + 1)}"
    if r < 0.7:
        return f"({expr(rng, d + 1)})"
    return f"{expr(rng, d + 1)} {rng.choice(['and', 'or'])} {expr(rng, d + 1)}"


def entity(rng, kind):
    if rng.random() < 0.1:
        return None
    eid = rng.choice({"resource": ["order:42", "fournisseur:gamma", "ticket:7"],
                      "principal": ["agent:bot", "agent:paiement"]}[kind])
    attrs = None if rng.random() < 0.15 else {a: rng.choice(VALUES) for a in rng.sample(ATTRS, rng.randint(0, 5))}
    anc = rng.sample(["account:acme", "group:team", "order:42"], rng.randint(0, 2))
    return {"id": eid, "attrs": attrs, "ancestors": anc}


def case(rng):
    e = expr(rng)
    r = rng.random()
    if r < 0.05:
        e = rng.choice(GARBAGE)
    elif r < 0.1:
        e = e[: rng.randint(0, len(e))]
    elif r < 0.13:
        i = rng.randint(0, len(e))
        e = e[:i] + rng.choice(["'", "(", ")", " and", ".", "=", "#", "\t"]) + e[i:]
    amount = rng.choice([None, "0", "80", "80.5", "500", "1192", "1192.004", "-1", "1e3", "999999999999.99"])
    return {"expr": e, "resource": entity(rng, "resource"), "principal": entity(rng, "principal"), "amount": amount}


def python(c):
    try:
        e = x.parse(c["expr"])
    except x.ExprError:
        return "err"

    def ent(v):
        return None if v is None else x.Entity(v["id"], v["attrs"], set(v["ancestors"]))
    env = x.Env(resource=ent(c["resource"]), principal=ent(c["principal"]),
                amount=None if c["amount"] is None else float(c["amount"]))
    r = x.evaluate(e, env)
    return {True: "t", False: "f", None: "u"}[r]


def rust(cases):
    out = subprocess.run([str(BINARY), "--expr-eval"], input=json.dumps(cases), capture_output=True,
                         text=True, timeout=300, check=True)
    return json.loads(out.stdout)


def run(n, seed):
    rng = random.Random(seed)
    cases = [case(rng) for _ in range(n)]
    got = rust(cases)
    bad = [(c, python(c), r) for c, r in zip(cases, got) if python(c) != r]
    return cases, got, bad


@pytest.mark.skipif(not BINARY.exists() and not os.environ.get("AMTHE_REQUIRE_RUST"), reason="cargo build --bin amthe_parser requis")
def test_python_and_rust_evaluate_every_expression_alike():
    _cases, got, bad = run(20000, 20261227)
    assert not bad, bad[:5]
    # Le banc couvre vraiment les quatre issues.
    for k in ("t", "f", "u", "err"):
        assert got.count(k) > 500, (k, got.count(k))


@pytest.mark.skipif(not BINARY.exists() and not os.environ.get("AMTHE_REQUIRE_RUST"), reason="cargo build --bin amthe_parser requis")
def test_amthe_math_conditions_from_the_comprehension_tests():
    sys.path.insert(0, str(ROOT / "conformance" / "math"))
    import grade_comprehension as g

    import amthe_math as m
    seen = set()
    for fn in g.TESTS.values():
        for s, _s2, _kw in fn().values():
            try:
                msg = m.parse(s)
            except m.MathError:
                continue
            for p in msg.portees:
                q = p.get("quand")
                if isinstance(q, str):
                    seen.add(q)
    assert seen
    rng = random.Random(7)
    cases = [{"expr": q, "resource": entity(rng, "resource"), "principal": entity(rng, "principal"),
              "amount": rng.choice([None, "1192", "60"])} for q in sorted(seen) for _ in range(50)]
    got = rust(cases)
    assert [python(c) for c in cases] == got


@pytest.mark.skipif(not BINARY.exists() and not os.environ.get("AMTHE_REQUIRE_RUST"), reason="cargo build --bin amthe_parser requis")
def test_harness_detects_a_wrong_python_evaluator(monkeypatch):
    # Un evaluateur faux (not inconnu -> vrai) doit etre vu.
    real = x.evaluate

    def wrong(e, env):
        if e[0] == "not" and real(e[1], env) is None:
            return True
        return real(e, env)
    monkeypatch.setattr(x, "evaluate", wrong)
    _, _, bad = run(3000, 1)
    assert len(bad) > 20


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    _, got, bad = run(a.n, a.seed)
    for c, p, r in bad[:10]:
        print(f"  {c['expr']!r} python={p} rust={r} {c}")
    print(f"{a.n} cas, {len(bad)} desaccords ; issues : " + ", ".join(f"{k}={got.count(k)}" for k in "tfu") +
          f", err={got.count('err')}")
