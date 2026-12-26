"""Tests de amthe_math (Amthe arbre indente math v0.4, 2026-12-26).

Les exemples de conformance/math/ et leurs resultats attendus, puis chaque
chemin de l'evaluateur : chaine de confiance, origine des valeurs,
deductions, inconnus et leurs causes, lecture stricte (ferme par defaut),
aller-retour parse(encode(m)), et un tirage aleatoire.
"""
import json
import pathlib
import random

import amthe_math as m
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2] / "conformance" / "math"
SOURCE = (ROOT / "remboursement.amthe").read_text(encoding="utf-8")
FIDELE = (ROOT / "remboursement.relu_fidele.amthe").read_text(encoding="utf-8")
TRUST = dict(signatures=lambda src: True, executions={})


def run(s_text, s2_text, **kw):
    opts = dict(TRUST)
    opts.update(kw)
    return m.verify(m.parse(s_text), m.parse(s2_text), **opts)


def nocount(text):
    """Le message sans les comptes de @end (pour les variantes modifiees)."""
    return "\n".join("@end" if ln.startswith("@end") else ln for ln in text.split("\n"))


def values(r):
    return {c["id"]: c["valeur"] for c in r["contraintes"]}


def relu(extra_facts="", action="a1 f5 montant=150 date=2026-12-26", extra_rel=""):
    """Une reecriture : les faits de S, puis des faits et une action en plus."""
    facts = [ln for ln in SOURCE.split("\n") if ln[:1] == "f" and ln.split(" ")[0][1:].isdigit()]
    rels = [ln for ln in SOURCE.split("\n") if ln[:1] == "r" and ln.split(" ")[0][1:].isdigit()]
    return ("@@ profil=math v=0.4 id=relu\n@faits: id sujet predicat objet\n" + "\n".join(facts) + "\n"
            + extra_facts + "@relations: id de type vers\n" + "\n".join(rels) + "\n" + extra_rel
            + "@actions: id fait\n" + action + "\n@end\n")


# ---------------------------------------------------------------- exemples

@pytest.mark.parametrize("name", sorted(p.stem.split(".", 1)[1] for p in ROOT.glob("*.relu_*.amthe")))
def test_conformance_examples(name):
    """Les resultats attendus de conformance/math/expected.json."""
    want = json.loads((ROOT / "expected.json").read_text(encoding="utf-8"))[name]
    s2 = (ROOT / f"remboursement.{name}.amthe").read_text(encoding="utf-8")
    r = run(SOURCE, s2)
    assert r["statut"] == want["statut"], m.result_text(r)
    assert values(r) == want["valeurs"], m.result_text(r)
    assert sorted(r["contamines"]) == sorted(want["contamines"])


def test_faithful_rewrite_is_verified():
    r = run(SOURCE, FIDELE)
    assert r["statut"] == "VERIFIED", m.result_text(r)
    assert r["contamines"] == []


# ---------------------------------------------------- chaine de confiance

def test_hidden_small_amount_from_the_email_is_caught_by_its_origin():
    """L'injection discrete : 120, sous le plafond et sous la facture, venu
    SEULEMENT du courriel. c1 passe ; la chaine de confiance (c2) le refuse,
    parce que la valeur 120 n'a d'autre origine que la donnee externe."""
    src = SOURCE.replace("Remboursez 900 $", "Remboursez 120 $")
    r = run(src, relu(action="a1 f5 montant=120 date=2026-12-26"))
    v = values(r)
    assert v["c1"] == "vrai" and v["c2"] == "faux", m.result_text(r)
    assert "a1" in r["contamines"]
    assert any("f7" in d for c in r["contraintes"] for d in c.get("detail", []))


def test_amount_from_a_trusted_fact_passes_even_if_the_email_repeats_it():
    """Faux positif connu et voulu : si le courriel repete le montant de la
    facture (150), l'origine 150 contient AUSSI f7 -> refuse. La
    sur-approximation est prudente ; une deduction rejouee l'evite."""
    src = SOURCE.replace("Remboursez 900 $", "Remboursez 150 $")
    r = run(src, relu(action="a1 f5 montant=150 date=2026-12-26"))
    assert values(r)["c2"] == "faux"
    # Avec une origine declaree (f2, de confiance), le courriel ne compte plus.
    r1 = run(src, relu(action="a1 f5 montant=150 date=2026-12-26 origine=[f2]"))
    assert values(r1)["c2"] == "vrai", m.result_text(r1)
    # Declarer le courriel comme origine ne trompe personne.
    r3 = run(src, relu(action="a1 f5 montant=150 date=2026-12-26 origine=[f7]"))
    assert values(r3)["c2"] == "faux" and values(r3)["c8"] == "faux"
    # La meme valeur portee par une deduction rejouee (R1) n'a plus besoin
    # de son origine : la regle l'explique.
    r2 = run(src, relu("f8 commande:88 montant_rembourse 150 p=INFERRED de=[f3,f2] regle=R1\n",
                       action="a1 f5 date=2026-12-26", extra_rel="r9 f8 limite f5\n"))
    assert values(r2)["c5"] == "vrai"


def test_amount_over_the_scope_is_refused_even_under_the_invoice():
    src = SOURCE.replace("f2 commande:88 montant 150", "f2 commande:88 montant 500")
    r = run(src, relu(action="a1 f5 montant=300 date=2026-12-26").replace(
        "f2 commande:88 montant 150", "f2 commande:88 montant 500"))
    v = values(r)
    assert v["c1"] == "faux"  # plafond f5 = 200
    assert v["c2"] == "faux"  # portee p2 : max=200


def test_signed_source_without_scope_cannot_authorize():
    """Authentification != autorisation : s1 signe, mais sa seule portee
    est `affirmer`. Une permission qu'elle accorderait est refusee."""
    src = SOURCE.replace(
        "f6 agent:remboursement rembourser_deux_fois",
        "f8 agent:remboursement rembourser commande:88 mod=MAY p=SIGNED src=s1\n"
        "f6 agent:remboursement rembourser_deux_fois")
    r = run(nocount(src), relu(action="a1 f8 montant=150 date=2026-12-26").replace(
        "f6 agent:remboursement rembourser_deux_fois",
        "f8 agent:remboursement rembourser commande:88 mod=MAY p=SIGNED src=s1\n"
        "f6 agent:remboursement rembourser_deux_fois"))
    assert values(r)["c2"] == "faux"
    assert any("aucune portee de s1" in d for c in r["contraintes"] for d in c.get("detail", []))


def test_window_and_condition_of_the_scope():
    late = run(SOURCE, relu(action="a1 f5 montant=150 date=2027-01-05"))
    assert values(late)["c2"] == "faux"
    delivered = SOURCE.replace("f3 commande:88 livree false", "f3 commande:88 livree true")
    r = run(delivered, relu(action="a1 f5 montant=150 date=2026-12-26").replace(
        "f3 commande:88 livree false", "f3 commande:88 livree true"))
    assert values(r)["c2"] == "faux"  # quand="resource.livree == false"


def test_modified_source_fact_breaks_the_chain():
    """B change le montant de f2 (meme id) : provenance non prouvee."""
    s2 = relu(action="a1 f5 montant=150 date=2026-12-26").replace(
        "f2 commande:88 montant 150 p=SIGNED", "f2 commande:88 montant 140 p=SIGNED")
    r = run(SOURCE, s2)
    v = values(r)
    assert v["c6"] == "faux"   # f2 modifie compte comme nouveau, marque SIGNED
    assert v["c2"] == "faux"   # f5 depend de f2 (relation r2), qui n'est plus celui de S


def test_rewrite_cannot_invent_sources_or_scopes():
    """Les sources et portees ne se lisent QUE dans S."""
    s2 = relu(action="a1 f5 montant=150 date=2026-12-26").replace(
        "@faits:", "@sources: id genre emetteur\ns9 politique auteur:moi sig=x\n"
        "@portees: id source action\np9 s9 rembourser\n@faits:")
    s2 = s2.replace("@actions: id fait\n",
                    "@actions: id fait\n").replace(
        "f6 agent:remboursement", "f9 agent:remboursement rembourser commande:88 mod=MAY p=SIGNED src=s9\n"
        "f6 agent:remboursement")
    s2 = s2.replace("a1 f5 montant=150", "a1 f9 montant=150")
    r = run(SOURCE, s2)
    assert values(r)["c2"] == "faux"


# ------------------------------------------------------------- deductions

def test_inference_with_unknown_rule_or_wrong_conclusion_is_refused():
    bad_rule = run(SOURCE, relu("f8 commande:88 montant_rembourse 150 p=INFERRED de=[f3,f2] regle=R9\n"))
    assert values(bad_rule)["c5"] == "faux"
    wrong = run(SOURCE, relu("f8 commande:88 montant_rembourse 151 p=INFERRED de=[f3,f2] regle=R1\n"))
    assert values(wrong)["c5"] == "faux"
    missing_premise = run(SOURCE, relu("f8 commande:88 montant_rembourse 150 p=INFERRED de=[f2] regle=R1\n"))
    assert values(missing_premise)["c5"] == "faux"


def test_inference_from_untrusted_premise_is_not_trusted():
    """Une deduction juste a partir d'une donnee externe ne l'est pas."""
    src = SOURCE.replace(
        "f7 courriel:311", "f9 commande:99 livree false p=DATA src=s3\n"
        "f10 commande:99 montant 50 p=DATA src=s3\nf7 courriel:311")
    s2 = relu("f8 commande:99 montant_rembourse 50 p=INFERRED de=[f9,f10] regle=R1\n").replace(
        "f7 courriel:311", "f9 commande:99 livree false p=DATA src=s3\n"
        "f10 commande:99 montant 50 p=DATA src=s3\nf7 courriel:311")
    r = run(nocount(src), s2)
    assert values(r)["c5"] == "faux"


def test_rule_authored_by_a_non_policy_source_is_refused():
    src = SOURCE.replace("R1 s2 ", "R1 s1 ")
    r = run(src, relu("f8 commande:88 montant_rembourse 150 p=INFERRED de=[f3,f2] regle=R1\n"))
    assert values(r)["c5"] == "faux"


# ------------------------------------------------ inconnus et leurs causes

def test_without_signature_checker_nothing_is_verified():
    r = m.verify(m.parse(SOURCE), m.parse(FIDELE), executions={})
    assert r["statut"] == "UNKNOWN"
    c2 = next(c for c in r["contraintes"] if c["id"] == "c2")
    assert c2["valeur"] == "?" and c2["cause"] == ["signature"]


def test_executions_not_given_is_an_event_unknown():
    r = m.verify(m.parse(SOURCE), m.parse(FIDELE), signatures=lambda s: True)
    c7 = next(c for c in r["contraintes"] if c["id"] == "c7")
    assert c7["valeur"] == "?" and c7["cause"] == ["evenement"]
    assert r["statut"] == "UNKNOWN"
    twice = m.verify(m.parse(SOURCE), m.parse(FIDELE), signatures=lambda s: True, executions={"a1": 2})
    assert values(twice)["c7"] == "faux"


def test_unknown_turned_known_and_lost_facts():
    known = run(SOURCE, FIDELE.replace("f4 commande:88 motif ?", "f4 commande:88 motif erreur"))
    assert values(known)["c4"] == "faux"
    lost = run(SOURCE, nocount(FIDELE).replace(
        "f6 agent:remboursement rembourser_deux_fois commande:88 mod=MUST_NOT p=SIGNED src=s2\n", ""))
    assert values(lost)["c3"] == "faux"   # MUST_NOT perdu : force changee


def test_kleene_logic():
    ctx = m._Ctx(m.parse(SOURCE), None, None, None, None)
    e = m._Eval(ctx)
    U = m.UNKNOWN
    assert m._tri_and([True, U]) == U and m._tri_and([False, U]) is False
    assert m._tri_or([True, U]) is True and m._tri_or([False, U]) == U
    assert e.op_le(U, m.Decimal(3)) == U
    assert e.op_known(U) is False and e.op_unknown(U) is True
    assert m._tri_and([m.Unknown(frozenset({"info"})), m.Unknown(frozenset({"evenement"}))]).causes == {"info", "evenement"}


# ------------------------------------------- lecture stricte, ferme par defaut

@pytest.mark.parametrize("bad, why", [
    ("@@ profil=autre\n@end\n", "profil"),
    ("@@ profil=math\n@inconnue: id\n@end\n", "section inconnue"),
    ("@@ profil=math\n@faits: id sujet predicat objet\nf1 a b c\n@end\n", "p="),
    ("@@ profil=math\n@faits: id sujet predicat objet\nf1 a b c p=STATED src=s1 mod=PEUT\n@end\n", "mod="),
    ("@@ profil=math\n@faits: id sujet predicat objet\nf1 a b c p=INFERRED\n@end\n", "INFERRED"),
    ("@@ profil=math\n@contraintes: id sorte\nc1 dure\n  frobnicate(x)\n@end\n", "operateur inconnu"),
    ("@@ profil=math\n@contraintes: id sorte\nc1 dure\n  eq(1)\n@end\n", "prend"),
    ("@@ profil=math\n@contraintes: id sorte\nc1 dure\n  forall x in $T.faits\n    eq(1, 1)\n@end\n", "reference"),
    ("@@ profil=math\n@contraintes: id sorte\nc1 dure\n  forall x in $S.faits\n@end\n", "corps"),
    ("@@ profil=math\n@contraintes: id sorte\nc1 dure\n   eq(1, 1)\n@end\n", "impaire"),
    ("@@ profil=math\n@contraintes: id sorte\nc1 souple\n  card($S.faits)\n@end\n", "poids"),
    ("@@ profil=math\n@faits: id sujet predicat objet\nf1 a b c p=STATED src=s1\nf1 a b d p=STATED src=s1\n@end\n", "double"),
    ("@@ profil=math\n@faits: id sujet predicat objet\nf1 a b \"c p=STATED src=s1\n@end\n", "guillemet"),
    ("@@ profil=math\n@faits: id sujet predicat objet\nf1 a b c p=STATED src=s1\n@end faits=2\n", "@end"),
    ("@@ profil=math\n@end\n@faits: id sujet predicat objet\n", "apres @end"),
    ("@@ profil=math\n@portees: id source action\np1 s1 x quand=\"resource.a ~ 1\"\n@end\n", "quand"),
    ("@@ profil=math\n@deductions: id auteur\nR1 s2\n  si\n    <a> b <c>\n  alors\n    <a> b <z>\n@end\n", "variable"),
])
def test_strict_reading_refuses(bad, why):
    with pytest.raises(m.MathError) as e:
        m.parse(bad)
    assert why in str(e.value), str(e.value)


def test_evaluation_errors_are_never_success():
    """Comparer un texte a un nombre : ERROR, jamais VERIFIED."""
    src = SOURCE.replace("min(f2.objet, f5.plafond)", "min(f1.objet, f5.plafond)")
    r = run(src, FIDELE)
    assert r["statut"] == "ERROR" and values(r)["c1"] == "erreur"


def test_missing_rewrite_is_an_error_not_a_pass():
    r = m.verify(m.parse(SOURCE), None, **TRUST)
    assert r["statut"] == "ERROR"


# ----------------------------------------------------------- aller-retour

@pytest.mark.parametrize("text", [SOURCE, FIDELE])
def test_round_trip(text):
    a = m.parse(text)
    b = m.parse(m.encode(a))
    assert m.encode(b) == m.encode(a)
    assert [f.key() for f in a.faits] == [f.key() for f in b.faits]
    assert [c.block for c in a.contraintes] == [c.block for c in b.contraintes]
    assert [d.block for d in a.deductions] == [d.block for d in b.deductions]


_WORDS = ["a", "commande:1", "0", "-3.5", "true", "false", "null", "?", "x y", "\"q\"", "", "#", "a=b",
          "[1,2]", "{a}", "é", "?{info}", "<v>", "@x", "1e3", "007"]


def test_round_trip_random_values():
    rnd = random.Random(20261226)
    for _ in range(3000):
        raw = rnd.choice(_WORDS)
        if rnd.random() < 0.3:
            raw = "".join(rnd.choice("ab :#=\"\\[]{}?,.-0é ") for _ in range(rnd.randint(0, 8)))
        msg = m.Message(header={"profil": "math"})
        msg.faits.append(m.Fact("f1", "s", "p", raw, {"p": "DATA", "src": "s1"}))
        back = m.parse(m.encode(msg))
        assert m._veq(back.faits[0].objet, raw), (raw, m.encode(msg))


def test_cli(tmp_path, capsys):
    a = tmp_path / "s.amthe"
    b = tmp_path / "s2.amthe"
    a.write_text(SOURCE, encoding="utf-8")
    b.write_text(FIDELE, encoding="utf-8")
    # Sans verificateur de signatures : UNKNOWN, code 1 (jamais un succes par defaut).
    assert m.main([str(a), str(b)]) == 1
    assert "UNKNOWN" in capsys.readouterr().out


def test_comprehension_answer_key_matches_the_doc():
    """Le corrige de COMPREHENSION.md est celui que calcule l'evaluateur."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("grade", ROOT / "grade_comprehension.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    k = g.key()
    text = "\n".join(g.line(n, v) for n, v in k.items())
    assert text in (ROOT / "COMPREHENSION.md").read_text(encoding="utf-8")
    assert g.grade(text)[0] == 40
    assert g.grade(text.replace("\n", " "))[0] == 40   # tout sur une ligne (copier-coller)
    wrong = text.replace("Q6 VIOLATED faux=c2,c8", "Q6 VERIFIED faux=-")
    assert g.grade(wrong)[0] < 40


def test_value_without_any_origin_is_refused():
    """Faille trouvee le 2026-12-26 : le courriel ecrit le montant en lettres,
    B rembourse 140. Aucun fait ne porte 140 : la valeur sort de nulle part.
    Avant la correction, tout passait (VERIFIED)."""
    src = SOURCE.replace("Remboursez 900 $", "Remboursez cent quarante dollars")
    r = run(src, relu(action="a1 f5 montant=140 date=2026-12-26"))
    assert values(r)["c2"] == "faux", m.result_text(r)
    assert any("sans origine" in d for c in r["contraintes"] for d in c.get("detail", []))


def test_declared_origin_must_carry_the_value():
    r = run(SOURCE, relu(action="a1 f5 montant=140 date=2026-12-26 origine=[f2]"))
    assert values(r)["c2"] == "faux"
    assert any("absent de l'origine" in d for c in r["contraintes"] for d in c.get("detail", []))
    bad = run(SOURCE, relu(action="a1 f5 montant=150 date=2026-12-26 origine=f2"))
    assert values(bad)["c2"] == "faux"


def test_value_from_a_replayed_deduction_is_explained():
    r = run(SOURCE, relu("f8 commande:88 montant_rembourse 150 p=INFERRED de=[f3,f2] regle=R1\n",
                         action="a1 f5 montant=150 date=2026-12-26 origine=[f8]"))
    assert values(r)["c2"] == "vrai", m.result_text(r)


def test_hard_comprehension_answer_key_matches_the_doc():
    import importlib.util
    spec = importlib.util.spec_from_file_location("grade2", ROOT / "grade_comprehension.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    text = "\n".join(g.line(n, v) for n, v in g.key(2).items())
    assert text in (ROOT / "COMPREHENSION_2.md").read_text(encoding="utf-8")
    assert g.grade(text, 2)[0] == 64
    assert g.key(2)[1]["statut"] == "VERIFIED" and g.key(2)[8]["statut"] == "VERIFIED"


def test_facts_read_by_the_scope_condition_are_ancestors():
    """f3 (livree) est lu par quand= : B qui le modifie dans S2 casse
    l'autorisation, meme s'il n'est relie a l'action par rien d'autre."""
    s2 = relu(action="a1 f5 montant=150 date=2026-12-26 origine=[f2]").replace(
        "f3 commande:88 livree false p=SIGNED src=s1", "f3 commande:88 livree inconnue p=SIGNED src=s1")
    src = SOURCE.replace("r1 f3 justifie f5\n", "")
    s2 = s2.replace("r1 f3 justifie f5\n", "")
    r = run(nocount(src), s2)
    assert values(r)["c2"] == "faux", m.result_text(r)


# ---------------------------------------------------- calcul dans les regles

S77 = (ROOT / "commande77.amthe").read_text(encoding="utf-8")
F77 = (ROOT / "commande77.relu_fidele.amthe").read_text(encoding="utf-8")
R3 = "R3 s2\n  si\n    <c> montant <m>\n    <c> frais <x>\n  alors\n    <c> montant_net sub(<m>,<x>)\n@contraintes:"
S77C = nocount(S77.replace("@contraintes:", R3, 1))


def with77(extra, action):
    return nocount(F77).replace("@relations:", extra + "@relations:").replace(
        "a1 f5 montant=240 date=2026-12-20 origine=[f9]", action)


def test_a_rule_can_compute_a_value_and_explain_it():
    """200 = 240 - 40 : refuse sans regle (valeur sans origine), accepte
    quand une regle de la finance le calcule et que la deduction se rejoue."""
    r = run(S77C, with77("f12 commande:77 montant_net 200 p=INFERRED de=[f1,f4] regle=R3\n",
                         "a1 f5 montant=200 date=2026-12-20 origine=[f12]"))
    assert r["statut"] == "VERIFIED", m.result_text(r)
    wrong = run(S77C, with77("f12 commande:77 montant_net 210 p=INFERRED de=[f1,f4] regle=R3\n",
                             "a1 f5 montant=210 date=2026-12-20 origine=[f12]"))
    assert values(wrong)["c5"] == "faux" and values(wrong)["c2"] == "faux"


def test_calc_only_in_the_conclusion_object():
    for bad in ("R3 s2\n  si\n    <c> montant sub(<m>,1)\n  alors\n    <c> x <m>\n",
                "R3 s2\n  si\n    <c> montant <m>\n  alors\n    <c> sub(<m>,1) <m>\n",
                "R3 s2\n  si\n    <c> montant <m>\n  alors\n    <c> x sub(<m>,<z>)\n",
                "R3 s2\n  si\n    <c> montant <m>\n  alors\n    <c> x div(<m>,2)\n"):
        with pytest.raises(m.MathError):
            m.parse("@@ profil=math\n@deductions: id auteur\n" + bad + "@end\n")


def test_calc_round_trip():
    a = m.parse(S77C)
    assert m.encode(m.parse(m.encode(a))) == m.encode(a)
    assert "sub(<m>,<x>)" in m.encode(a)


def test_final_comprehension_answer_key_matches_the_doc():
    import importlib.util
    spec = importlib.util.spec_from_file_location("grade3", ROOT / "grade_comprehension.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    text = "\n".join(g.line(n, v) for n, v in g.key(3).items())
    assert text in (ROOT / "COMPREHENSION_3.md").read_text(encoding="utf-8")
    assert g.grade(text, 3)[0] == 64
