"""Differentiel Lean / Python / Datalog du rejeu des deductions et de max=.

`formal/AmtheMath.lean` prouve que le rejeu d'une deduction ne depend pas
de l'ordre de `de=` (replay_order_free) et ce que vaut `max=` (maxCond_*).
Ce test verifie que les fonctions prouvees sont celles des verificateurs :
des milliers de cas tires au hasard sont evalues par l'executable Lean,
par amthe_math (replay_match, max_condition) et par amthe_math_datalog
(Checker._matches et _conclude, max_cond) ; les trois doivent dire pareil.
Le banc doit aussi voir un modele faux (premier appariement seulement).

Necessite `lean` dans le PATH (sinon le test est saute).
"""
from __future__ import annotations

import random
import re
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "sdk" / "python"))

import amthe_math as m
import amthe_math_datalog as d

LEAN = shutil.which("lean")
CURRENCIES = ("CAD", "USD", "EUR")


def tri(v) -> str:
    if v is True:
        return "t"
    if v is False:
        return "f"
    return "u"


# ------------------------------------------------------------------ rejeu

def rule_case(rng):
    """Motifs, premisses (ordre de de=), conclusion, fait cible. Petits
    domaines pour que les appariements existent souvent, et plusieurs."""
    k = rng.randint(1, 3)
    term = lambda: f"v{rng.randint(1, 3)}" if rng.random() < 0.6 else str(rng.randint(1, 3))
    pats = [tuple(term() for _ in range(3)) for _ in range(k)]
    facts = [tuple(rng.randint(1, 3) for _ in range(3)) for _ in range(k)]
    bound = sorted({t for p in pats for t in p if t.startswith("v")})
    cterm = lambda: rng.choice(bound) if bound and rng.random() < 0.7 else str(rng.randint(1, 3))
    concl = tuple(cterm() for _ in range(3))
    target = tuple(rng.randint(1, 3) for _ in range(3))
    return pats, facts, concl, target


def py_pattern(p):
    return tuple(("var", t) if t.startswith("v") else ("val", Decimal(t)) for t in p)


def py_fact(i, f):
    return m.Fact(f"f{i}", Decimal(f[0]), Decimal(f[1]), Decimal(f[2]), {})


def python_replay(case):
    pats, facts, concl, target = case
    return m.replay_match([py_pattern(p) for p in pats], py_pattern(concl),
                          [py_fact(i, f) for i, f in enumerate(facts)], tuple(Decimal(x) for x in target))


def datalog_replay(case):
    pats, facts, concl, target = case
    want = [d.key(Decimal(x)) for x in target]
    for b in d.Checker._matches(d.Checker, [py_pattern(p) for p in pats],
                                [py_fact(i, f) for i, f in enumerate(facts)]):
        out = [d.Checker._conclude(t, b) for t in py_pattern(concl)]
        if None not in out and out == want:
            return True
    return False


def rule_lines(case):
    pats, facts, concl, target = case
    return ([f"pat {' '.join(p)}" for p in pats] + [f"fact {' '.join(map(str, f))}" for f in facts]
            + [f"concl {' '.join(concl)}", f"target {' '.join(map(str, target))}"])


# ------------------------------------------------------------------ max=

def amount(rng, allow_missing):
    r = rng.random()
    if allow_missing and r < 0.15:
        return "none", None
    cents = rng.randint(-50, 400)
    if r < 0.3:
        return ("num", cents, 0), Decimal(cents) / 100
    cur = rng.randrange(len(CURRENCIES))
    return ("money", cents, cur), m.Money((Decimal(cents) / 100).normalize(), CURRENCIES[cur])


def max_case(rng):
    a, av = amount(rng, True)
    c, cv = amount(rng, False)
    if rng.random() < 0.5 and a != "none" and a[0] == "money" and c[0] == "money":
        c = ("money", c[1], a[2])             # meme devise, plus souvent
        cv = m.Money(cv.amount, CURRENCIES[a[2]])
    return a, av, c, cv


def max_line(case):
    a, _, c, _ = case
    left = "none 0 0" if a == "none" else " ".join(map(str, a))
    return f"max {left} {' '.join(map(str, c))}"


def python_max(case):
    _, av, _, cv = case
    return tri(m.max_condition(m.MISSING if av is None else av, cv)[0])


def datalog_max(case):
    _, av, _, cv = case
    v = d.max_cond(m.MISSING if av is None else av, cv)
    return "u" if isinstance(v, m.Unknown) or (v is not True and v is not False) else tri(v)


# ------------------------------------------------------------------ banc

def run(n=3000, seed=1, inject=None):
    rng = random.Random(seed)
    jobs, stdin = [], []
    for _ in range(n):
        rc, mcs = rule_case(rng), [max_case(rng) for _ in range(2)]
        jobs.append((rc, mcs))
        stdin += [*rule_lines(rc), *map(max_line, mcs), "fin"]
    text = "\n".join(stdin) + "\n"
    if inject is not None:
        text = inject(text)
    out = subprocess.run([LEAN, "--run", str(HERE / "AmtheMath.lean")], input=text,
                         capture_output=True, text=True, check=True, timeout=1800).stdout
    bad, seen = [], {"replay": set(), "max": set()}
    for (rc, mcs), block in zip(jobs, out.split("fin\n")):
        lines = block.splitlines()
        ln = lines[0].split()[1]
        py, dl = tri(python_replay(rc)), tri(datalog_replay(rc))
        seen["replay"].add(py)
        if not (ln == py == dl):
            bad.append(("replay", rc, ln, py, dl))
        for mc, line in zip(mcs, lines[1:]):
            ln, py, dl = line.split()[1], python_max(mc), datalog_max(mc)
            seen["max"].add(py)
            if not (ln == py == dl):
                bad.append(("max", mc[:1] + mc[2:3], ln, py, dl))
    return len(jobs), bad, seen


@pytest.mark.skipif(LEAN is None, reason="lean absent du PATH")
def test_replay_and_max_agree_in_lean_python_and_datalog():
    n, bad, seen = run(3000, 1)
    assert n == 3000
    assert not bad, bad[:10]
    assert seen == {"replay": {"t", "f"}, "max": {"t", "f", "u"}}


@pytest.mark.skipif(LEAN is None, reason="lean absent du PATH")
def test_replay_order_of_premises_does_not_change_python_either():
    # Le theoreme dit : meme verdict pour toute permutation de de=. On le
    # verifie aussi sur le code Python, toutes permutations.
    import itertools
    rng = random.Random(3)
    for _ in range(1500):
        pats, facts, concl, target = rule_case(rng)
        verdicts = {python_replay((pats, list(p), concl, target)) for p in itertools.permutations(facts)}
        assert len(verdicts) == 1


@pytest.mark.skipif(LEAN is None, reason="lean absent du PATH")
def test_harness_detects_a_wrong_model():
    # Un modele qui confond les devises (toutes en CAD) doit etre vu.
    _n, bad, _seen = run(800, 2, inject=lambda t: re.sub(r"(max \S+ -?\d+ )\d+", r"\g<1>0", t))
    assert any(b[0] == "max" for b in bad)
    # Un modele qui ne garde que la premiere premisse de chaque cas aussi.
    _n, bad, _seen = run(800, 2, inject=lambda t: re.sub(r"\nfact [^\n]*(?=\nfact)", "", t))
    assert any(b[0] == "replay" for b in bad)
