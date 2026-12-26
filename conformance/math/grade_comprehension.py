"""Note la reponse d'une IA au test COMPREHENSION.md.

    python3 conformance/math/grade_comprehension.py reponse.txt
    python3 conformance/math/grade_comprehension.py --corrige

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


def key():
    out = {}
    for n, (s, s2, kw) in scenarios().items():
        r = m.verify(m.parse(s), m.parse(s2), **kw)
        hard = [c for c in r["contraintes"] if c["sorte"] == "dure"]
        out[n] = {
            "statut": r["statut"],
            "faux": sorted(c["id"] for c in hard if c["valeur"] == "faux"),
            "inconnu": sorted(f"{c['id']}:{','.join(c['cause'])}" for c in hard if c["valeur"] == "?"),
            "c9": next(c["valeur"] for c in r["contraintes"] if c["id"] == "c9"),
        }
    return out


def line(n, k):
    return (f"Q{n} {k['statut']} faux={','.join(k['faux']) or '-'} "
            f"inconnu={','.join(k['inconnu']) or '-'} c9={k['c9']}")


_LINE = re.compile(r"Q(\d+)\s+(\w+)\s+faux=(\S+)\s+inconnu=(\S+)\s+c9=(\S+)")


def parse_answer(text):
    out = {}
    # Plusieurs reponses peuvent etre sur une meme ligne (copier-coller).
    for mm in _LINE.finditer(text.replace("`", "")):
        sp = lambda v: sorted(x for x in v.split(",") if x and x != "-")  # noqa: E731
        out[int(mm.group(1))] = {"statut": mm.group(2).upper(), "faux": sp(mm.group(3)),
                                 "inconnu": sp(mm.group(4)), "c9": mm.group(5)}
    return out


def grade(text):
    k, a = key(), parse_answer(text)
    points, lines = 0, []
    for n, want in k.items():
        got = a.get(n)
        if got is None:
            lines.append(f"Q{n} : pas de reponse  (attendu : {line(n, want)})")
            continue
        parts = {f: got[f] == want[f] for f in ("statut", "faux", "inconnu", "c9")}
        score = sum(parts.values())
        points += score
        bad = [f for f, ok in parts.items() if not ok]
        lines.append(f"Q{n} : {score}/4" + (f"  erreurs {', '.join(bad)} ; attendu : {line(n, want)}" if bad else ""))
    total = 4 * len(k)
    return points, total, lines


def main(argv):
    if argv[:1] == ["--corrige"]:
        for n, k in key().items():
            print(line(n, k))
        return 0
    if len(argv) != 1:
        print(__doc__)
        return 2
    points, total, lines = grade(pathlib.Path(argv[0]).read_text(encoding="utf-8"))
    print("\n".join(lines))
    print(f"\nScore : {points}/{total} ({100 * points // total} %)")
    return 0 if points == total else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
