"""Compare les deux lecteurs du format AMTHE Math (2026-12-27).

`canon_ref(text)` : forme canonique du message lu par le lecteur de
reference (`amthe_math.parse`), dans le meme format que
`amthe_math_reader2.canon`. `compare(text)` : None si les deux lecteurs sont
d'accord (meme refus, ou meme message), sinon la description de l'ecart.
`mutate(rng, text)` : une mutation de texte (caracteres de syntaxe,
indentation, lignes).

    python3 amthe_math_reader_diff.py --fuzz 5000 --seed 1
"""
from __future__ import annotations

import random
import sys
from decimal import Decimal
from pathlib import Path

import amthe_math as m
import amthe_math_reader2 as r2

ROOT = Path(__file__).resolve().parent.parent.parent


def cv(v):
    """Valeur du premier lecteur -> forme canonique."""
    if isinstance(v, m.Unknown):
        return ("?", tuple(sorted(v.causes)))
    if v is True or v is False:
        return ("b", v)
    if v is None:
        return ("null",)
    if isinstance(v, str):
        return ("s", v)
    if isinstance(v, Decimal):
        return ("n", v)
    if isinstance(v, m.Money):
        return ("m", v.amount.normalize(), v.currency)
    if isinstance(v, (list, tuple)):
        return ("l", tuple(cv(x) for x in v))
    if isinstance(v, frozenset):
        return ("set", tuple(sorted((cv(x) for x in v), key=repr)))
    if isinstance(v, m.Interval):
        return ("t", v.start, v.end)
    return ("autre", repr(v))


def _term(t):
    k = t[0]
    if k == "call":
        return ("call", t[1], tuple(_term(a) for a in t[2]))
    if k == "bind":
        return ("bind", t[1], t[2], _term(t[3]), _term(t[4]))
    if k == "ref":
        return t
    if k == "name":
        return ("name", t[1], tuple(t[2]), t[3])
    if k == "lit":
        return ("lit", cv(t[1]))
    return ("autre", repr(t))


def _pattern(p):
    out = []
    for t in p:
        if t[0] == "var":
            out.append(t)
        elif t[0] == "val":
            out.append(("val", cv(t[1])))
        else:
            out.append(("calc", t[1], tuple(a if a[0] == "var" else ("val", cv(a[1])) for a in t[2])))
    return tuple(out)


def _block(section, b):
    if b is None or section == "portees":
        return None
    if section == "deductions":
        return ("rule", tuple(_pattern(p) for p in b["si"]), _pattern(b["alors"]))
    return _term(b)


def canon_ref(text: str):
    msg = m.parse(text)

    def row(section, cells, block):
        return (tuple(sorted((k, cv(v)) for k, v in cells.items())), _block(section, block))
    out = {"header": tuple(sorted((k, cv(v)) for k, v in msg.header.items())),
           "end": tuple(sorted((k, cv(v)) for k, v in msg.end.items()))}
    for k in m.SECTIONS:
        if k == "faits":
            out[k] = tuple(row(k, {"id": f.id, "sujet": f.sujet, "predicat": f.predicat, "objet": f.objet,
                                   **f.fields}, None) for f in msg.faits)
        else:
            out[k] = tuple(row(k, x.cells, x.block) for x in getattr(msg, k))
    out["imported"] = tuple(row("contraintes", x.cells, x.block) for x in msg.imported)
    return out


def _one(fn, text):
    try:
        return "ok", fn(text)
    except (m.MathError, r2.ReadError) as e:
        return "refus", str(e)
    except RecursionError:
        return "exception", "RecursionError"
    except Exception as e:  # noqa: BLE001 -- une exception non prevue est un ecart a signaler
        return "exception", f"{type(e).__name__}: {e}"


def compare(text: str):
    a, b = _one(canon_ref, text), _one(r2.canon, text)
    if a[0] == b[0] == "refus":
        return None
    if a[0] == b[0] == "ok" and a[1] == b[1]:
        return None
    if a[0] == b[0] == "ok":
        diff = [k for k in a[1] if a[1][k] != b[1][k]]
        return f"lus differemment ({', '.join(diff)})"
    return f"lecteur 1 : {a[0]} {str(a[1])[:120] if a[0] != 'ok' else ''} / lecteur 2 : {b[0]} " \
           f"{str(b[1])[:120] if b[0] != 'ok' else ''}"


SNIPPETS = ['"', "[", "]", "{", "}", "(", ")", ",", "=", "#", " #", "?", "?{info}", "\\", "\t", "  ", " ",
            "\n", "-", ".", "'", "<", ">", "$", "0", "1.50", "CAD", "e5", "null", "true", "@", "@end",
            "\r", "\x0b", "é", "x=1", " x=1", " id=z", "mod=null", "?{info,}", "--"]


def mutate(rng: random.Random, text: str) -> str:
    lines = text.split("\n")
    for _ in range(rng.randint(1, 3)):
        k = rng.randrange(8)
        i = rng.randrange(len(lines))
        line = lines[i]
        if k == 0 and line:                                   # inserer un caractere de syntaxe
            j = rng.randint(0, len(line))
            lines[i] = line[:j] + rng.choice(SNIPPETS) + line[j:]
        elif k == 1 and line:                                 # effacer un morceau
            j = rng.randrange(len(line))
            lines[i] = line[:j] + line[j + rng.randint(1, 4):]
        elif k == 2:                                          # indentation
            lines[i] = rng.choice(["", " ", "  ", "    ", "\t"]) + line.lstrip(" ")
        elif k == 3:                                          # dupliquer une ligne
            lines.insert(i, line)
        elif k == 4 and len(lines) > 2:                       # echanger deux lignes
            j = rng.randrange(len(lines))
            lines[i], lines[j] = lines[j], lines[i]
        elif k == 5 and len(lines) > 2:                       # supprimer une ligne
            del lines[i]
        elif k == 6 and line:                                 # remplacer un mot
            words = line.split(" ")
            w = rng.randrange(len(words))
            words[w] = rng.choice(SNIPPETS + ["v=0.5", "profil=math", "sorte", "dure", "souple",
                                              "poids=2", "p=SIGNED", "src=s1", "de=[f1]", "regle=R1",
                                              "si", "alors", "forall", "and(", "not", "add(<a>,1)"])
            lines[i] = " ".join(words)
        elif k == 7 and line.strip():                         # couper une ligne en deux
            j = rng.randint(0, len(line))
            lines[i: i + 1] = [line[:j], line[j:]]
    return "\n".join(lines)


CELL_ALPHABET = list('?{}[]",=\\-.0123456789eE+ ') + ["CAD", "USD", "info", "evenement", "true", "null",
                                                     "abc", "x:1", "é", "'", "<a>", "$S", "(", ")"]
FORMULA_WORDS = ["and", "or", "not", "eq", "le", "add", "card", "in", "known", "forall", "exists", "x", "a",
                 "a.montant", "f1.plafond", "x'", "$S.faits", "$S2.actions", "$X", "1", "2.5", "-0", "150CAD",
                 "?", '"t"', "[1,2]", "{a}", "true", "(", ")", ",", " ", "  ", "in", "abs", "dependances"]


def cell_word(rng):
    return "".join(rng.choice(CELL_ALPHABET) for _ in range(rng.randint(1, 7))).replace(" ", "")


def template_cases(rng, n):
    """Messages valides dans lesquels une cellule ou une ligne de formule est tiree au hasard."""
    head = "@@ v=0.8 profil=math\n@sources: id genre emetteur\ns1 agent a\n@faits: id sujet predicat objet\n"
    for _ in range(n):
        if rng.random() < 0.5:
            w = cell_word(rng) or "?"
            yield head + f"f1 x plafond {w} p=SIGNED src=s1 note={cell_word(rng) or 'z'}\n@end faits=1"
        else:
            line = "".join(rng.choice(FORMULA_WORDS) + rng.choice(["", "", " ", "(", ",", ")"])
                           for _ in range(rng.randint(1, 8)))
            kids = "".join(f"\n    {rng.choice(FORMULA_WORDS)}" for _ in range(rng.randint(0, 2)))
            yield head + ("f1 x plafond 3 p=SIGNED src=s1\n@contraintes: id sorte\n"
                          f"C1 dure\n  {line}{kids}\n@end")


def corpus():
    sys.path.insert(0, str(ROOT / "conformance" / "math"))
    import grade_comprehension as g
    seen = set()
    for fn in g.TESTS.values():
        for s, s2, _ in fn().values():
            for t in (s, s2):
                if t not in seen:
                    seen.add(t)
                    yield t
    for p in sorted((ROOT / "conformance" / "math").glob("*.amthe")):
        t = p.read_text(encoding="utf-8")
        if t not in seen:
            seen.add(t)
            yield t


def run(fuzz=0, seed=1, show=10):
    base = list(corpus())
    rng = random.Random(seed)
    cases = list(base) + [mutate(rng, rng.choice(base)) for _ in range(fuzz)]
    cases += list(template_cases(rng, fuzz))
    bad, accepted = [], 0
    for t in cases:
        d = compare(t)
        if d is None:
            try:
                r2.canon(t)
                accepted += 1
            except (r2.ReadError, m.MathError):
                pass
        else:
            bad.append((t, d))
    return len(cases), accepted, bad


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuzz", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--show", type=int, default=8)
    a = ap.parse_args()
    n, acc, bad = run(a.fuzz, a.seed)
    kinds = {}
    for t, d in bad:
        kinds.setdefault(d.split(":")[0][:60], []).append((t, d))
    for k, lst in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
        print(f"== {len(lst)} x {k}")
        for t, d in lst[: a.show]:
            print("   ", d[:300])
    print(f"{n} textes, {acc} acceptes par les deux, {len(bad)} ecarts")
