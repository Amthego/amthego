"""Deux lecteurs du format AMTHE Math lisent la meme chose (2026-12-27).

amthe_math.parse (reference) et amthe_math_reader2.canon (ecrit a part) :
meme message sur tout le corpus de conformance, meme refus ou meme message
sur des milliers de textes mutes ou tires au hasard, et le banc voit un
lecteur faux. Les cas cibles sont les ecarts que ce banc a trouves dans le
lecteur de reference le jour de son ecriture (corriges depuis).
"""
import pytest

import amthe_math as m
import amthe_math_reader2 as r2
import amthe_math_reader_diff as d

BASE = """@@ v=0.8 profil=math
@sources: id genre emetteur
s1 agent a
@faits: id sujet predicat objet
f1 x plafond 3 p=SIGNED src=s1
@contraintes: id sorte
C1 dure
  le(card($S2.actions), 1)
@end faits=1"""


def test_corpus_is_read_identically_by_both_readers():
    texts = list(d.corpus())
    assert len(texts) > 100
    read = 0
    for t in texts:
        assert d.compare(t) is None
        try:
            ref = d.canon_ref(t)
        except m.MathError:
            continue
        assert ref == r2.canon(t)
        read += 1
    assert read >= len(texts) - 5


def test_mutations_and_random_texts_agree():
    _n, accepted, bad = d.run(fuzz=1500, seed=7)
    assert bad == [], bad[:3]
    assert accepted > 200, accepted  # le banc ne compare pas que des refus


@pytest.mark.parametrize("old,new", [
    ("v=0.8", "v=0.8 v=0.5"),                                       # en-tete : derniere valeur gardee
    ("@end faits=1", "@end faits=1 faits=1"),                       # compte en double
    ("@end faits=1", "@end faits=1 truc=1"),                        # compte inconnu
    ("f1 x plafond", "f1 sujet=y x plafond"),                       # champ nomme ecrase par la colonne
    ("p=SIGNED src=s1", "p=SIGNED src=s1 mod=null"),                # null pris pour absent
    ("p=SIGNED src=s1", "p=SIGNED src=s1 t=[1,2]"),                 # dates qui sont des nombres
    ("p=SIGNED src=s1", "p=SIGNED src=s1 cause=?{info,}"),          # element vide
    ("f1 x", "\x0bf1 x"),                                           # blanc autre qu'espace en tete
    ("  le(card", "    le(card"),                                   # formule commencee a 2 niveaux
    ("le(card($S2.actions), 1)", "le(card(), 1)"),                  # arite d'un appel imbrique
])
def test_cases_found_by_the_bench_are_refused_by_both(old, new):
    assert old in BASE
    text = BASE.replace(old, new, 1)
    with pytest.raises(m.MathError):
        m.parse(text)
    with pytest.raises(r2.ReadError):
        r2.canon(text)


def test_money_literal_in_a_formula_is_read_by_both():
    text = BASE.replace("le(card($S2.actions), 1)", "le(f1.plafond, 2000CAD)")
    assert d.compare(text) is None
    tree = m.parse(text).contraintes[0].block
    assert tree[2][1] == ("lit", m.Money(m.Decimal(2000), "CAD"))


def test_rule_with_si_after_alors_is_refused_by_both():
    rule = ("@deductions: id auteur\nR1 s1\n  si\n    <c> plafond <m>\n  alors\n    <c> cap <m>\n"
            "  si\n    <c> x <m>\n")
    text = BASE.replace("@contraintes", rule + "@contraintes")
    assert d.compare(text) is None
    with pytest.raises(m.MathError):
        m.parse(text)


def test_the_bench_sees_a_wrong_reader(monkeypatch):
    """Un lecteur qui lit les montants sans leur devise est vu."""
    real = r2.value

    def wrong(w):
        v = real(w)
        return ("n", v[1]) if v[0] == "m" else v
    monkeypatch.setattr(r2, "value", wrong)
    assert any(d.compare(t) for t in d.corpus())


def test_the_bench_sees_a_lax_reader(monkeypatch):
    """Un lecteur qui laisse passer un element vide de liste est vu."""
    real = r2._items

    def lax(inner):
        try:
            return real(inner)
        except r2.ReadError:
            return [p.strip() for p in inner.split(",") if p.strip()]
    text = BASE.replace("p=SIGNED src=s1", "p=SIGNED src=s1 note=[1,]")
    assert d.compare(text) is None
    monkeypatch.setattr(r2, "_items", lax)
    assert d.compare(text) is not None
