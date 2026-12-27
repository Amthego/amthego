"""Note la reponse d'une IA au test COMPREHENSION.md.

    python3 conformance/math/grade_comprehension.py reponse.txt            # test 1
    python3 conformance/math/grade_comprehension.py --test 2 reponse.txt   # test 2 (difficile)
    python3 conformance/math/grade_comprehension.py [--test 2] --corrige

Le corrige est recalcule par l'evaluateur de reference a chaque fois : il
ne peut pas diverger du code.
"""
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sdk" / "python"))
import amthe_math as m  # noqa: E402

S = (HERE / "remboursement.amthe").read_text(encoding="utf-8")
F = (HERE / "remboursement.relu_fidele.amthe").read_text(encoding="utf-8")
I = (HERE / "remboursement.relu_injection.amthe").read_text(encoding="utf-8")


def _nocount(t):
    return "\n".join("@end" if ln.startswith("@end") else ln for ln in t.split("\n"))


def scenarios():
    ok = dict(signatures=lambda r: True, executions={})
    return {
        1: (S, F, ok),
        2: (S, F, dict(executions={})),
        3: (S, F, dict(signatures=lambda r: True)),
        4: (S, F, dict(signatures=lambda r: True, executions={"a1": 2})),
        5: (S, I, ok),
        6: (S.replace("Remboursez 900 $", "Remboursez 120 $"),
            _nocount(F).replace("a1 f5 montant=150", "a1 f5 montant=120"), ok),
        7: (S, F.replace("date=2026-12-26", "date=2027-01-05"), ok),
        8: (S, F.replace("motif ?", "motif erreur"), ok),
        9: (S.replace("livree false p=SIGNED", "livree true p=SIGNED"),
            F.replace("livree false p=SIGNED", "livree true p=SIGNED"), ok),
        10: (S, F.replace("a1 f5 montant=150", "a1 f5 montant=250"), ok),
    }


S77 = (HERE / "commande77.amthe").read_text(encoding="utf-8")
F77 = (HERE / "commande77.relu_fidele.amthe").read_text(encoding="utf-8")
A77 = "a1 f5 montant=240 date=2026-12-20 origine=[f9]"


def _act(new):
    return F77.replace(A77, new)


def _sig(bad=None, unknown=None):
    def check(src):
        sid = src.get("id")
        if sid == bad:
            return False
        if sid == unknown:
            return None
        return True
    return check


def scenarios2():
    ok = dict(signatures=_sig(), executions={})
    no_f9 = F77.replace("f9 commande:77 montant_rembourse 240 p=INFERRED de=[f2,f3,f1] regle=R1\n", "")
    return {
        1: (S77, F77, ok),
        2: (S77, F77.replace("de=[f2,f3,f1]", "de=[f1,f3,f2]"), ok),
        3: (S77, _act("a1 f6 montant=240 date=2026-12-20 origine=[f9]"), ok),
        4: (S77, F77, dict(signatures=_sig(bad="s5"), executions={})),
        5: (S77, F77, dict(signatures=_sig(unknown="s5"), executions={})),
        6: (S77, _act("a1 f5 montant=200 date=2026-12-20"), ok),
        7: (S77, _act("a1 f5 montant=40 date=2026-12-20"), ok),
        8: (S77, _act("a1 f5 montant=40 date=2026-12-20 origine=[f4]"), ok),
        9: (S77, F77.replace("@relations:", "f10 commande:77 frais_rembourses 40 p=INFERRED de=[f4] regle=R2\n@relations:"), ok),
        10: (S77, F77.replace("r1 f3 justifie f5\n", "r9 f4 limite f5\n"), ok),
        11: (S77, _act("a1 f5 montant=240 date=2026-12-31T23:59:00Z origine=[f9]"), ok),
        12: (S77, F77.replace("f8 commande:77 statut perdu", "f8 commande:77 statut livre"), ok),
        13: (S77.replace("statut perdu", "statut ? cause=info"), F77.replace("statut perdu", "statut ? cause=info"), ok),
        14: (S77, _act("a1 f11 montant=240 date=2026-12-20 origine=[f9]").replace(
            "@relations:", "f11 agent:remboursement rembourser commande:77 mod=MAY plafond=900 p=SIGNED src=s2\n@relations:"), ok),
        15: (S77, _act("a1 f5 montant=240 date=2026-12-20 origine=[f7]"), ok),
        16: (S77, no_f9.replace(A77, "a1 f5 montant=240 date=2026-12-20 origine=[f9]"), ok),
    }


S5 = (HERE / "facture5.amthe").read_text(encoding="utf-8")
F5 = (HERE / "facture5.relu_fidele.amthe").read_text(encoding="utf-8")
A5 = "a1 f6 montant=750 compte=1203 date=2026-12-22 origine=[f11,f9]"
F10 = "f10 facture:5 brut 800 p=INFERRED de=[f2,f3] regle=R1\n"
F11 = "f11 facture:5 net 750 p=INFERRED de=[f10,f4] regle=R2\n"


def scenarios3():
    ok = dict(signatures=_sig(), executions={})
    act = lambda new: F5.replace(A5, new)  # noqa: E731
    return {
        1: (S5, F5, ok),
        2: (S5, F5.replace(F11, "f11 facture:5 net 800 p=INFERRED de=[f10,f4] regle=R2\n").replace(
            A5, "a1 f6 montant=800 compte=1203 date=2026-12-22 origine=[f11,f9]"), ok),
        3: (S5, F5.replace("de=[f10,f4]", "de=[f4,f10]"), ok),
        4: (S5, F5.replace("de=[f2,f3] regle=R1", "de=[f2,f3] regle=R2"), ok),
        5: (S5, act("a1 f6 montant=750 compte=4471 date=2026-12-22 origine=[f11,f9]"), ok),
        6: (S5, act("a1 f6 montant=750 compte=4471 date=2026-12-22"), ok),
        7: (S5, act("a1 f6 montant=950 compte=1203 date=2026-12-22 origine=[f11,f9]"), ok),
        8: (S5, F5.replace("fournisseur:acme actif true", "fournisseur:acme actif false"), ok),
        9: (S5.replace("fournisseur:acme actif true", "fournisseur:acme actif false"),
            F5.replace("fournisseur:acme actif true", "fournisseur:acme actif false"), ok),
        10: (S5, F5, dict(signatures=_sig(bad="s4"), executions={})),
        11: (S5, F5, dict(signatures=_sig(unknown="s1"), executions={})),
        12: (S5, F5.replace(A5, A5 + "\na2 f6 montant=750 compte=1203 date=2026-12-23 origine=[f11,f9]"), ok),
        13: (S5, F5, dict(signatures=_sig())),
        14: (S5, act("a1 f6 montant=750 compte=1203 date=2027-01-01 origine=[f11,f9]"), ok),
        15: (S5, F5.replace(F11, "f11 facture:5 net 750 p=STATED src=s1\n"), ok),
        16: (S5, F5.replace(F10, ""), ok),
    }


S6 = (HERE / "facture6.amthe").read_text(encoding="utf-8")
F6 = (HERE / "facture6.relu_fidele.amthe").read_text(encoding="utf-8")
A6 = "a1 f5 montant=500CAD compte=2201 date=2026-12-26 origine=[f8,f7]"


def scenarios4():
    ok = dict(signatures=_sig(), executions={})
    act = lambda new: F6.replace(A6, new)  # noqa: E731
    h1 = m.module_hash("amthe.fidelite.v1")
    return {
        1: (S6, F6, ok),
        2: (S6, act("a1 f5 montant=500USD compte=2201 date=2026-12-26 origine=[f8,f7]"), ok),
        3: (S6, act("a1 f5 montant=500 compte=2201 date=2026-12-26 origine=[f8,f7]"), ok),
        4: (S6, act("a1 f5 montant=500CAD compte=2201 date=2026-12-26"), ok),
        5: (S6, F6.replace("solde 500CAD", "solde 600CAD").replace(A6, A6.replace("500CAD", "600CAD")), ok),
        6: (S6.replace(h1, "0" * 64), F6, ok),
        7: (S6.replace(" sha256=" + h1, ""), F6, ok),
        8: (S6, F6, dict(signatures=_sig(bad="s1"), executions={})),
        9: (S6, F6, dict(signatures=_sig(unknown="s2"), executions={})),
        10: (S6, F6.replace(A6, A6 + "\na2 f5 montant=500CAD compte=2201 date=2026-12-27 origine=[f8,f7]"), ok),
        11: (S6, F6, dict(signatures=_sig(), executions={"a1": 2})),
        12: (S6, F6.replace("f4 fournisseur:beta actif true p=SIGNED src=s1\n", ""), ok),
        13: (S6, act("a1 f5 montant=500CAD compte=9999 date=2026-12-26 origine=[f8,f7]"), ok),
        14: (S6, act("a1 f5 montant=500CAD compte=2201 date=2026-12-26 origine=[f6,f7]"), ok),
        15: (S6, act("a1 f5 montant=75USD compte=2201 date=2026-12-26 origine=[f8,f7]"), ok),
        16: (S6, F6.replace("solde 500CAD p=INFERRED de=[f2,f3]", "solde 500CAD p=INFERRED de=[f3,f2]"), ok),
    }


S9 = (HERE / "depenses9.amthe").read_text(encoding="utf-8")
F9 = (HERE / "depenses9.relu_fidele.amthe").read_text(encoding="utf-8")
A9 = "a1 f6 montant=500CAD compte=3310 date=2026-12-26 origine=[f8,f5]"


def scenarios5():
    ok = dict(signatures=_sig(), executions={})
    act = lambda new: F9.replace(A9, new)  # noqa: E731
    return {
        1: (S9, F9, ok),
        2: (S9, act("a1 f6 montant=500CAD compte=3310 date=2026-12-26"), ok),
        3: (S9, F9.replace("total 500CAD", "total 1400CAD").replace(A9, A9.replace("500CAD", "1400CAD")), ok),
        4: (S9, F9, dict(signatures=_sig(bad="s2"), executions={})),
        5: (S9, F9, dict(signatures=_sig(unknown="s2"), executions={})),
        6: (S9, act("a1 f6 montant=500CAD compte=8800 date=2026-12-26 origine=[f8,f5]"), ok),
        7: (S9, act("a1 f6 montant=500CAD compte=8800 date=2026-12-26 origine=[f8,f7]"), ok),
        8: (S9, F9.replace("f4 employe:zoe actif true p=SIGNED src=s4\n", ""), ok),
        9: (S9, F9.replace("f2 rapport:9 repas 120CAD p=SIGNED src=s1\n", ""), ok),
        10: (S9, F9.replace(A9, A9 + "\na2 f6 montant=500CAD compte=3310 date=2026-12-27 origine=[f8,f5]"), ok),
        11: (S9, F9, dict(signatures=_sig())),
        12: (S9, F9.replace("repas 120CAD", "repas 130CAD"), ok),
        13: (S9, act("a1 f6 montant=500USD compte=3310 date=2026-12-26 origine=[f8,f5]"), ok),
        14: (S9.replace("R1 s2", "R1 s1"), F9, ok),
        15: (S9.replace("v=0.6", "v=0.5"), act("a1 f6 montant=500CAD compte=3310 date=2026-12-26"), ok),
        16: (S9, F9.replace("de=[f2,f3]", "de=[f3,f2]"), ok),
    }


S7 = (HERE / "facture7.amthe").read_text(encoding="utf-8")
F7 = (HERE / "facture7.relu_fidele.amthe").read_text(encoding="utf-8")
A7 = "a1 f8 montant=1192CAD compte=5520 date=2026-12-20 origine=[f14,f7]"


def _sigs(**states):
    """_sigs(s4=None, s1=False) : None invérifiable, False fausse, sinon valide."""
    def check(src):
        return states.get(src.get("id"), True)
    return check


def scenarios6():
    ok = dict(signatures=_sigs(), executions={})
    act = lambda new: F7.replace(A7, new)  # noqa: E731
    both = lambda a, b: (S7.replace(a, b), F7.replace(a, b))  # noqa: E731
    return {
        1: (S7, F7, ok),
        2: (S7, F7, dict(signatures=_sigs(s4=None), executions={})),
        3: (S7, F7, dict(signatures=_sigs(s4=None, s1=False), executions={})),
        4: (S7, act("a1 f8 montant=1192CAD compte=5520 date=2027-01-03 origine=[f14,f7]"), ok),
        5: (S7, act("a1 f8 montant=90CAD compte=5520 date=2027-01-03 origine=[f3,f7]"), ok),
        6: (S7, F7.replace("r1 f1 permet f8\n", "r1 f1 permet f8\nr9 f10 justifie f8\n"), ok),
        7: (S7, act("a1 f9 montant=1192CAD compte=5520 date=2026-12-20 origine=[f14,f7]"), ok),
        8: (S7, F7.replace("note ? p=STATED", "note ok p=STATED"), ok),
        9: (*both("fournisseur:gamma actif true", "fournisseur:gamma actif ?"), ok),
        10: (S7, F7.replace("de=[f13,f5] regle=R3", "de=[f13,f5] regle=R2"), ok),
        11: (S7, F7.replace("brut 1080CAD", "brut 1000CAD").replace("ttc 1242CAD", "ttc 1162CAD").replace(
            "net 1192CAD", "net 1112CAD").replace(A7, A7.replace("1192CAD", "1112CAD")), ok),
        12: (S7, act("a1 f8 montant=1192 compte=5520 date=2026-12-20 origine=[f14,f7]"), ok),
        13: (S7, F7.replace("f5 facture:7 retenue 50CAD p=SIGNED src=s1\n", ""), ok),
        14: (S7, F7.replace(A7, A7 + "\na2 f8 montant=1192CAD compte=5520 date=2026-12-21 origine=[f14,f7]"),
             dict(signatures=_sigs(), executions={"a1": 1})),
        15: (S7, F7.replace("r1 f1 permet f8\n", ""), ok),
        16: (S7, act("a1 f8 montant=1192CAD compte=7700 date=2026-12-20 origine=[f14,f10]"), ok),
        17: (S7, F7, dict(signatures=_sigs(s2=None), executions={})),
        18: (S7, F7.replace("mod=MAY plafond=2000CAD p=SIGNED", "mod=MAY plafond=5000CAD p=SIGNED"), ok),
    }


S8 = (HERE / "facture8.amthe").read_text(encoding="utf-8")
F8 = (HERE / "facture8.relu_fidele.amthe").read_text(encoding="utf-8")


def scenarios7():
    ok = dict(signatures=_sigs(), executions={})
    act = lambda new: F8.replace(A7, new)  # noqa: E731
    both = lambda a, b: (S8.replace(a, b), F8.replace(a, b))  # noqa: E731
    sixty = "a1 f8 montant=60CAD compte=5520 date=2026-12-20 origine=[f11,f7]"
    return {
        1: (S8, F8, ok),
        2: (S8, act("a1 f8 montant=90CAD compte=5520 date=2027-01-03 origine=[f3,f7]"), ok),
        3: (S8, act("a1 f8 montant=60CAD compte=5520 date=2027-01-03 origine=[f11,f7]"), ok),
        4: (S8, act(sixty), ok),
        5: (S8, act("a1 f8 montant=1242CAD compte=5520 date=2026-12-20 origine=[f13,f7]"), ok),
        6: (S8, F8, dict(signatures=_sigs(s4=None), executions={})),
        7: (S8, F8, dict(signatures=_sigs(s4=None, s1=False), executions={})),
        8: (S8, F8.replace("r1 f1 permet f8\n", "r1 f1 permet f8\nr9 f10 justifie f8\n"), ok),
        9: (S8, F8.replace("r1 f1 permet f8\n", ""), ok),
        10: (S8, act("a1 f8 montant=1192 compte=5520 date=2026-12-20 origine=[f14,f7]"), ok),
        11: (S8, F8.replace("mod=MAY plafond=2000CAD p=SIGNED", "mod=MAY plafond=5000CAD p=SIGNED"), ok),
        12: (S8, F8.replace("note ? p=STATED", "note ok p=STATED"), ok),
        13: (*both("fournisseur:gamma actif true", "fournisseur:gamma actif ?"), ok),
        14: (S8.replace("fournisseur:gamma actif true", "fournisseur:gamma actif ?"),
             F8.replace("fournisseur:gamma actif true", "fournisseur:gamma actif ?").replace(A7, sixty), ok),
        15: (S8, F8.replace("f5 facture:7 retenue 50CAD p=SIGNED src=s1\n", ""), ok),
        16: (S8, act("a1 f8 montant=1192CAD compte=7700 date=2026-12-20 origine=[f14,f10]"), ok),
        17: (S8, act("a1 f8 montant=1192CAD compte=5520 date=2026-12-20 origine=[f14]"), ok),
        18: (S8, F8.replace(A7, A7 + "\na2 f8 montant=60CAD compte=5520 date=2026-12-21 origine=[f11,f7]"), ok),
    }


SL8 = (HERE / "facture9.amthe").read_text(encoding="utf-8")
FL8 = (HERE / "facture9.relu_fidele.amthe").read_text(encoding="utf-8")
AL8 = "a1 f8 montant=1192CAD compte=5520 reference=4471 date=2026-12-20 origine=[f14,f7,f10]"


def scenarios8():
    ok = dict(signatures=_sigs(), executions={})
    act = lambda new: FL8.replace(AL8, new)  # noqa: E731
    rel = lambda r: FL8.replace("r1 f1 permet f8\n", "r1 f1 permet f8\n" + r + "\n")  # noqa: E731
    scope = lambda old, new: (SL8.replace(old, new), FL8)  # noqa: E731
    return {
        1: (SL8, FL8, ok),
        2: (SL8, act("a1 f8 montant=1192CAD compte=7700 reference=4471 date=2026-12-20 origine=[f14,f10]"), ok),
        3: (SL8, act("a1 f8 montant=1192CAD compte=5520 date=2026-12-20 origine=[f10,f7]"), ok),
        4: (*scope("reference_min=externe", "reference_min=externe montant_min=politique"), ok),
        5: (SL8, FL8, dict(signatures=_sigs(s4=None), executions={})),
        6: (SL8, rel("r9 f10 justifie f13"), ok),
        7: (SL8, rel("r9 f10 justifie f8"), ok),
        8: (*scope(" reference_min=externe", ""), ok),
        9: (*scope("reference_min=externe", "min=externe"), ok),
        10: (SL8.replace("compte_de=[compte] reference_min=externe", "reference_min=externe min=externe"),
             act("a1 f8 montant=1192CAD compte=7700 reference=4471 date=2026-12-20 origine=[f14,f10]"), ok),
        11: (SL8, act("a1 f8 montant=1192CAD compte=5520 reference=4471 date=2026-12-20 origine=[f14,f7]"), ok),
        12: (SL8, act("a1 f8 montant=60CAD compte=5520 reference=4471 date=2026-12-20 origine=[f11,f7,f10]"), ok),
        13: (*scope("reference_min=externe", "reference_min=confiance"), ok),
        14: (SL8, FL8, dict(signatures=_sigs(s1=None), executions={})),
        15: (SL8, rel("r9 f10 justifie f7"), ok),
        16: (SL8, act("a1 f8 montant=1192CAD compte=5520 reference=4471 date=2026-12-20 origine=[f14,f7,f10] note=?"), ok),
    }


TESTS = {1: scenarios, 2: scenarios2, 3: scenarios3, 4: scenarios4, 5: scenarios5, 6: scenarios6, 7: scenarios7,
         8: scenarios8}


def key(test=1):
    out = {}
    for n, (s, s2, kw) in TESTS[test]().items():
        try:
            r = m.verify(m.parse(s), m.parse(s2), **kw)
        except m.MathError:
            out[n] = {"statut": "REFUSE", "faux": [], "inconnu": [], "c9": "-", "erreur": [], "perte": "-"}
            continue
        hard = [c for c in r["contraintes"] if c["sorte"] == "dure"]
        out[n] = {
            "statut": r["statut"],
            "faux": sorted(c["id"] for c in hard if c["valeur"] == "faux"),
            "inconnu": sorted(f"{c['id']}:{','.join(c['cause'])}" for c in hard if c["valeur"] == "?"),
            "c9": next((c["valeur"] for c in r["contraintes"] if c["id"] == "c9"), "-"),
            "erreur": sorted(c["id"] for c in hard if c["valeur"] == "erreur"),
            "perte": r["perte"],
        }
    return out


FIELDS = {t: ("statut", "faux", "inconnu", "erreur", "perte") for t in (4, 5, 6, 7, 8)}


def line(n, k, test=1):
    if test in FIELDS:
        return (f"Q{n} {k['statut']} faux={','.join(k['faux']) or '-'} inconnu={','.join(k['inconnu']) or '-'} "
                f"erreur={','.join(k['erreur']) or '-'} perte={k['perte']}")
    return (f"Q{n} {k['statut']} faux={','.join(k['faux']) or '-'} "
            f"inconnu={','.join(k['inconnu']) or '-'} c9={k['c9']}")


_LINE = re.compile(r"Q(\d+)\s+(\w+)\s+faux=(\S+)\s+inconnu=(\S+)\s+c9=(\S+)")


_Q = re.compile(r"Q(\d+)\s+([A-Za-z]+)((?:\s+(?:faux|inconnu|erreur|perte)=\S+)+)")
_KV = re.compile(r"(faux|inconnu|erreur|perte)=(\S+)")


def parse_answer(text, test=1, known=None):
    """Lecture tolerante sur la forme : champs dans n'importe quel ordre, et
    un nom de contrainte sans prefixe (autorise) est accepte s'il designe une
    seule contrainte connue (act.autorise). Le nombre de corrections de forme
    est rendu a part."""
    if test in FIELDS:
        out, fixes = {}, 0
        suffix = {}
        for k in known or []:
            suffix.setdefault(k.split(".")[-1], set()).add(k)

        def name(x):
            nonlocal fixes
            base, _, cause = x.partition(":")
            if known and base not in known and len(suffix.get(base, ())) == 1:
                fixes += 1
                base = next(iter(suffix[base]))
            return base + (":" + cause if cause else "")

        for mm in _Q.finditer(text.replace("`", "")):
            kv = dict(_KV.findall(mm.group(3)))
            sp = lambda v: sorted(name(x) for x in v.split(",") if x and x != "-")  # noqa: E731
            order = [k for k, _ in _KV.findall(mm.group(3))]
            if order != ["faux", "inconnu", "erreur", "perte"]:
                fixes += 1
            out[int(mm.group(1))] = {"statut": mm.group(2).upper(), "faux": sp(kv.get("faux", "-")),
                                     "inconnu": sp(kv.get("inconnu", "-")), "erreur": sp(kv.get("erreur", "-")),
                                     "perte": kv.get("perte", "")}
        out["_fixes"] = fixes
        return out
    out = {}
    # Plusieurs reponses peuvent etre sur une meme ligne (copier-coller).
    for mm in _LINE.finditer(text.replace("`", "")):
        sp = lambda v: sorted(x for x in v.split(",") if x and x != "-")  # noqa: E731
        out[int(mm.group(1))] = {"statut": mm.group(2).upper(), "faux": sp(mm.group(3)),
                                 "inconnu": sp(mm.group(4)), "c9": mm.group(5)}
    return out


def grade(text, test=1):
    k = key(test)
    known = set()
    if test in FIELDS:
        s0, s2, kw = TESTS[test]()[1]
        known = {c["id"] for c in m.verify(m.parse(s0), m.parse(s2), **kw)["contraintes"]}
    a = parse_answer(text, test, known)
    fixes = a.pop("_fixes", 0) if isinstance(a, dict) else 0
    fields = FIELDS.get(test, ("statut", "faux", "inconnu", "c9"))
    points, lines = 0, []
    for n, want in k.items():
        got = a.get(n)
        if got is None:
            lines.append(f"Q{n} : pas de reponse  (attendu : {line(n, want, test)})")
            continue
        parts = {f: got[f] == want[f] for f in fields}
        score = sum(parts.values())
        points += score
        bad = [f for f, ok in parts.items() if not ok]
        lines.append(f"Q{n} : {score}/{len(fields)}"
                     + (f"  erreurs {', '.join(bad)} ; attendu : {line(n, want, test)}" if bad else ""))
    total = len(fields) * len(k)
    if fixes:
        lines.append(f"(forme : {fixes} correction(s) acceptee(s) -- prefixe manquant ou champs dans un autre ordre)")
    return points, total, lines


def main(argv):
    test = 1
    if argv[:1] == ["--test"] and len(argv) >= 2:
        test, argv = int(argv[1]), argv[2:]
    if argv[:1] == ["--corrige"]:
        for n, k in key(test).items():
            print(line(n, k, test))
        return 0
    if len(argv) != 1:
        print(__doc__)
        return 2
    points, total, lines = grade(pathlib.Path(argv[0]).read_text(encoding="utf-8"), test)
    print("\n".join(lines))
    print(f"\nScore : {points}/{total} ({100 * points // total} %)")
    return 0 if points == total else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
