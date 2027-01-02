"""
test_amthe_math_datalog.py -- second verificateur d'AMTHE Math (Datalog) et
tests differentiels contre amthe_math.py (2026-12-27).
"""
import importlib.util
import random
import re
import subprocess
import sys
from pathlib import Path

import pytest

import amthe_math as m
import amthe_math_datalog as d

ROOT = Path(__file__).resolve().parents[2] / "conformance" / "math"


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


g = _load("grade_dl", "grade_comprehension.py")
df = _load("differential_dl", "differential.py")
OK = {"signatures": lambda src: True, "executions": {}}


def test_both_verifiers_agree_on_every_comprehension_scenario():
    n = 0
    for name, s, s2, kw in df.cases():
        r = df.compare(s, s2, kw)
        if r is None:
            continue
        n += 1
        assert r == [], (name, r)
    assert n >= 100


def test_both_verifiers_agree_on_mutated_messages():
    rng = random.Random(20261227)
    base = list(df.cases())
    compared = 0
    for _ in range(400):
        _, s, s2, kw = rng.choice(base)
        s, s2, kw = df.mutate(rng, s, s2, kw)
        r = df.compare(s, s2, kw)
        if r is not None:
            compared += 1
            assert r == [], r
    assert compared > 300


def test_the_harness_catches_an_injected_bug(monkeypatch):
    monkeypatch.setattr(d.Checker, "_covered", lambda self, sid, f: any(p.get("source") == sid for p in self.s.portees))
    bad = [r for _, s, s2, kw in df.cases() if (r := df.compare(s, s2, kw))]
    assert bad


def test_unstratified_program_is_refused():
    with pytest.raises(ValueError, match="stratifiee"):
        d.Program([[(("p", (d.X,)), [d.pos("q", d.X), d.neg("p", d.X)])]])


# --- les quatre trouvailles (corrigees dans amthe_math.py le 2026-12-27) ---

def _rule_with_two_hours(order):
    s = g.S8.replace("R3 s4\n", "R4 s2\n  si\n    <f> heures <h>\n    <f> heures <k>\n  alors\n"
                     "    <f> ecart sub(<h>,<k>)\nR3 s4\n").replace("deductions=3", "deductions=4")
    two = "f2 facture:7 heures 12 p=SIGNED src=s1\nf20 facture:7 heures 2 p=SIGNED src=s1\n"
    s = s.replace("f2 facture:7 heures 12 p=SIGNED src=s1\n", two).replace("faits=12", "faits=13")
    s2 = g.F8.replace("f2 facture:7 heures 12 p=SIGNED src=s1\n", two).replace(
        "f12 facture:7 brut", f"f21 facture:7 ecart 10 p=INFERRED de=[{order}] regle=R4\nf12 facture:7 brut")
    return m.parse(s), m.parse(s2)


@pytest.mark.parametrize("order", ["f2,f20", "f20,f2"])
def test_premise_order_does_not_change_a_deduction(order):
    s, s2 = _rule_with_two_hours(order)
    ctx = m._Ctx(s, s2, OK["signatures"], {}, None)
    assert m.derives(ctx, m._Ref(s2.fact("f21"), "S2")) is True
    c = d.check(s, s2, **OK)
    assert c.derives(c.node("S2", "f21"), c.db) is True


def test_an_attribute_not_read_by_the_condition_does_not_matter():
    s = g.S8.replace("s4 politique auteur:audit sig=ed25519:exemple-74\n",
                     "s4 politique auteur:audit sig=ed25519:exemple-74\ns5 agent agent:notation sig=ed25519:x\n")
    s = s.replace("sources=4", "sources=5").replace(
        "p2 s1 affirmer ressource=fournisseur:*\n", "p2 s1 affirmer ressource=fournisseur:*\np5 s5 affirmer ressource=fournisseur:*\n"
    ).replace("portees=4", "portees=5")
    cote = "f16 fournisseur:gamma cote 5 p=SIGNED src=s5\nf15 fournisseur:gamma note"
    s = s.replace("f15 fournisseur:gamma note", cote).replace("faits=12", "faits=13")
    s2 = g.F8.replace("f15 fournisseur:gamma note", cote)
    sig = lambda src: None if src.get("id") == "s5" else True
    r = m.verify(m.parse(s), m.parse(s2), signatures=sig, executions={})
    assert r["statut"] == "VERIFIED", m.result_text(r)
    # ... mais un attribut LU (actif) de confiance inconnue rend bien inconnu.
    s3 = s.replace("f6 fournisseur:gamma actif true p=SIGNED src=s1", "f6 fournisseur:gamma actif true p=SIGNED src=s5")
    s4 = s2.replace("f6 fournisseur:gamma actif true p=SIGNED src=s1", "f6 fournisseur:gamma actif true p=SIGNED src=s5")
    r = m.verify(m.parse(s3), m.parse(s4), signatures=sig, executions={})
    assert r["statut"] == "UNKNOWN", m.result_text(r)


@pytest.mark.parametrize("base", ["test1", "test7"])
def test_a_text_amount_is_an_error_not_a_crash(base):
    if base == "test7":
        s, s2 = g.S8, g.F8.replace(g.A7, "a1 f8 montant=abc compte=5520 date=2026-12-20 origine=[f14,f7]")
    else:
        s, s2, _ = g.TESTS[1]()[1]
        s2 = __import__("re").sub(r"montant=\S+", "montant=abc", s2, count=1)
    r = m.verify(m.parse(s), m.parse(s2), **OK)
    assert r["statut"] == "ERROR", m.result_text(r)
    assert df.compare(s, s2, OK) == []


def test_who_may_refund_delivery_418():
    """docs/AMTHE_MASTER.md : la contradiction tranchee, et le remboursement par humain:anne. Les deux verificateurs."""
    s = (ROOT / "livraison418.amthe").read_text(encoding="utf-8")
    r = (ROOT / "livraison418.relu_fidele.amthe").read_text(encoding="utf-8")

    def put(text, a, b):
        assert text.count(a) == 1, a
        return text.replace(a, b)

    relu = lambda a, b: (s, put(r, a, b))  # noqa: E731
    both = lambda a, b: (put(s, a, b), put(r, a, b))  # noqa: E731
    anne = lambda ok: {"signatures": lambda row: ok if row.get("id") == "s2" else True}  # noqa: E731
    for what, (a, b), kw, want in [
        ("Anne rembourse 40.00CAD", (s, r), {}, "VERIFIED"),
        ("plus que le plafond", relu("montant=40.00CAD", "montant=45.00CAD"), {}, "VIOLATED"),
        ("le robot", relu("a1 f6", "a1 f7"), {}, "VIOLATED"),
        ("deux fois", (s, r), {"executions": {"a1": 2}}, "VIOLATED"),
        ("on ne sait pas si c'est deja fait", (s, r), {"executions": {"a1": None}}, "UNKNOWN"),
        ("signature d'Anne non verifiable", (s, r), anne(None), "UNKNOWN"),
        ("fausse signature d'Anne", (s, r), anne(False), "VIOLATED"),
        ("arbitrage appuye sur l'estimation", both("p=INFERRED de=[f2]", "p=INFERRED de=[f3]"), {}, "VIOLATED"),
        ("sec, d'apres l'estimation", both("mouille p=INFERRED de=[f2]", "sec p=INFERRED de=[f3]"), {}, "VIOLATED"),
        ("le robot signe le contraire", both("depot sec p=DATA src=s4", "depot sec p=SIGNED src=s1"), {}, "VIOLATED"),
        ("trop tard", relu("date=2027-01-02", "date=2027-02-03"), {}, "VIOLATED"),
    ]:
        kw = {"signatures": lambda row: True, "executions": {"a1": 1}, **kw}
        assert m.verify(m.parse(a), m.parse(b), **kw)["statut"] == want, what
        assert df.compare(a, b, kw) == [], what
    page = (ROOT.parents[1] / "docs" / "AMTHE_MASTER.md").read_text(encoding="utf-8")
    shown = re.search("```\n(@portees.*?)\n```", page, re.S)[1]
    assert set(shown.split("\n")) <= set(s.split("\n"))            # la page montre des lignes du vrai message
    # La commande : sans trousseau, les signatures sont inconnues ; elle le dit, et ne dit pas VERIFIED.
    files = [str(ROOT / f"livraison418{x}.amthe") for x in ("", ".relu_fidele")]
    cmd = subprocess.run([sys.executable, m.__file__, *files], capture_output=True, text=True, encoding="utf-8")
    assert cmd.returncode == 1 and "UNKNOWN" in cmd.stdout, cmd.stderr
