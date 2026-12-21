#!/usr/bin/env python3
"""
make_formes_vectors.py -- vecteurs des formes AMTHE specialisees
(amthe_formes : serie, graphe, conversation, appels, matrice, mixte,
changements, relationnel ; diff et apply), pour que le SDK TypeScript
produise exactement le meme texte et relise exactement les memes valeurs que
le SDK Python (2026-12-21).

    python3 scripts/make_formes_vectors.py   # -> sdk/typescript/test/formes_vectors.json
    python3 scripts/make_formes_vectors.py 5000 /tmp/v.json   # plus de documents, ailleurs

Contenu :
  encode   chaque document passe par chaque forme : le texte, ou un refus ;
           puis la relecture de ce texte : la valeur, ou un refus ;
  decode   des textes abimes (un caractere en moins, en plus, une ligne
           doublee...) et des textes ecrits a la main : la valeur, ou un refus ;
  diff     des paires de documents : les operations et le document obtenu ;
  apply    des operations, valides ou non : le document obtenu, ou un refus.

Exclus (le texte differerait en JavaScript, pas la valeur) : les nombres a
virgule entiers (1.0) ou en notation exponentielle, les entiers au-dela de
2**53, les nombres non finis, et les cles qui ressemblent a des entiers
(JavaScript les place en premier).
"""
import json
import math
import random
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "sdk" / "python"))
import amthe_formes as F  # noqa: E402

OUT = REPO / "sdk" / "typescript" / "test" / "formes_vectors.json"
FORMS = list(F.ENCODERS)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 500
INT_KEY = re.compile(r"^(0|[1-9]\d*)$")


def js_safe(v):
    """La meme valeur et le meme texte en JavaScript."""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return True
    if isinstance(v, int):
        return abs(v) <= 2 ** 53
    if isinstance(v, float):
        return math.isfinite(v) and not v.is_integer() and "e" not in repr(v)
    if isinstance(v, list):
        return all(js_safe(x) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and not (INT_KEY.match(k) and int(k) < 2 ** 32 - 1) and js_safe(x)
                   for k, x in v.items())
    return False


def dumps(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


# ------------------------------------------------------------ documents

NASTY = ["", " ", "a b", "#x", "\\y", "-", ".", "null", "true", "1", "01", "x>", "k=v", "|2", "[a", "a,b", "a:b",
         '"q"', "l1\nl2", "\n", "é 漢", "?", "@x", "!", "trail  ", "ligne\n#titre\n\\x", "a: b", "x[2]", "- y",
         "{z}", "tab\there", "~/", "a/b"]


def sval(r):
    return r.choice([None, True, False, r.randint(-9, 99), round(r.random() * 100, 3), r.choice(NASTY)])


def key(r):
    return r.choice(["a", "b c", "montant", "x", "2.34.0", "lodash.get", "k>v", "a:b", "-d", "?q", "#h", "", "é",
                     "Release notes", "x[1]", "__proto__", "t", "id", "name"])


def nested(r, depth=0):
    roll = r.random()
    if depth > 3 or roll < 0.35:
        return sval(r) if r.random() < 0.9 else {"$unknown": r.choice([{}, {"sigma": 0.3}])}
    if roll < 0.6:
        return {key(r): nested(r, depth + 1) for _ in range(r.randint(0, 4))}
    if roll < 0.8:
        ks = [key(r) for _ in range(r.randint(1, 3))]
        rows = [{k: nested(r, depth + 2) if r.random() < 0.2 else sval(r) for k in ks} for _ in range(r.randint(2, 4))]
        if r.random() < 0.3:
            rows[-1][key(r)] = sval(r)
        return rows
    return [nested(r, depth + 1) for _ in range(r.randint(0, 4))]


def generated(seed):
    r = random.Random(seed)
    k = r.choice(["serie", "graphe", "conv", "appels", "matrice", "nested", "nested", "patch"])
    if k == "serie":
        n = r.randint(3, 7)
        fmt = r.choice(["iso", "int", "date", "espace", "min", "offset", "neg"])
        keys = ["t"] + [r.choice(["v", "w", "x y", "etat"]) + str(i) for i in range(r.randint(1, 3))]

        def tt(i):
            return {"iso": f"2026-11-24T10:{i:02d}:00Z", "int": 1000 + 30 * i, "date": f"2026-02-{25 + i:02d}"
                    if i < 4 else f"2026-03-{i - 3:02d}", "espace": f"2026-11-24 23:{50 + i:02d}:00",
                    "min": f"2026-12-31T23:{55 + i:02d}Z" if i < 5 else f"2027-01-01T00:{i - 5:02d}Z",
                    "offset": f"2026-11-24T10:00:{i * 7:02d}+00:00", "neg": 50 - 20 * i}[fmt]
        d = [{"t": tt(i), **{kk: sval(r) for kk in keys[1:]}} for i in range(n)]
        if r.random() < 0.2:
            d[r.randrange(n)]["t"] = tt(n + 3)
        if r.random() < 0.4:
            d = {"capteur": sval(r), "mesures": d}
    elif k == "graphe":
        ids = [f"n{i}" for i in range(r.randint(1, 5))]
        d = {"nodes": [{"id": i, "label": sval(r), **({"x": sval(r)} if r.random() < 0.3 else {})} for i in ids],
             "edges": [{"source": r.choice(ids), "target": r.choice(ids + ["a b"] if r.random() < 0.1 else ids),
                        "type": sval(r)} for _ in range(r.randint(1, 6))]}
        if r.random() < 0.4:
            d["directed"] = sval(r)
    elif k == "conv":
        d = [{"role": r.choice(["user", "assistant", "tool", "system"]),
              **({"content": r.choice(NASTY + [None, [1]])} if r.random() < 0.9 else {}),
              **({"name": sval(r)} if r.random() < 0.2 else {})} for _ in range(r.randint(1, 5))]
        if r.random() < 0.3:
            d = {"model": "m", "messages": d}
    elif k == "appels":
        d = [{"name": r.choice(["f", "rembourser", "get_x"]),
              "arguments": {r.choice(["a", "b c", "montant", "x"]): sval(r) for _ in range(r.randint(0, 3))},
              **({"id": sval(r)} if r.random() < 0.3 else {})} for _ in range(r.randint(1, 3))]
        if r.random() < 0.4:
            d = d[0]
    elif k == "matrice":
        d = ([round(r.uniform(-5, 5), r.randint(1, 3)) for _ in range(r.randint(1, 6))] if r.random() < 0.5
             else [[r.randint(-9, 9) for _ in range(3)] for _ in range(r.randint(1, 4))])
    elif k == "patch":
        a, b = nested(r), nested(r)
        d = F.diff(a, b) or [{"op": "test", "path": "", "value": a}]
    else:
        d = nested(r)
    return d


FIXED = [
    {"capteur": "s1", "mesures": [{"t": f"2026-11-24T10:{i:02d}:00Z", "temp": 21.5 + i, "etat": "a b"} for i in range(5)]},
    {"directed": True, "nodes": [{"id": "n1", "label": "Alice"}, {"id": "n2", "label": "Bob", "age": 3}],
     "edges": [{"source": "n1", "target": "n2", "type": "knows"}, {"source": "n2", "target": "n1", "type": "x"}]},
    [{"role": "system", "content": "Tu es un agent.\n# pas un titre"}, {"role": "user", "content": ""},
     {"role": "assistant", "content": None, "tool_calls": [{"id": "c1"}]}, {"role": "tool", "content": "\\ok\n"},
     {"role": "assistant"}],
    [{"name": "rembourser", "arguments": {"commande": "o1", "montant": 80, "motif": "colis, abime"}},
     {"name": "g", "arguments": {"a b": None}, "result": {"ok": True}}],
    {"name": "rembourser", "arguments": {"commande": "o1", "montant": 80}},
    [[1, 2], [3, 4], [5, 6]], [1, 2.5, -3],
    {"crate": {"name": "serde", "downloads": 17}, "keywords": [{"id": "a", "n": 1}, {"id": "b", "n": 2, "x": None}],
     "tags": ["web"], "deps": [{"a": 1}, [2]]},
    [{"a": 1}, {"a": 2}],
    {"name": "react", "engines": {"node": ">=0.10"}, "repository": {"url": "git+x", "type": "git"},
     "maintainers": [{"name": "fb", "email": "a@x"}, {"name": "bot", "email": "b@x"}],
     "files": [{"p": "a"}, {"p": "b", "size": 3}], "pay": {"$unknown": {"why": "bank"}}, "lodash.get": 1,
     "keywords": ["react"]},
    [{"a": 1}, [2]], {}, [], 5, None, "texte", {"a": {"b": {"c": {}}}},
    [{"t": 0, "v": 1}, {"t": 60, "v": 2}, {"t": 120, "v": 3}],
    {"series": [{"date": "2024-02-28", "v": 1}, {"date": "2024-02-29", "v": 2}, {"date": "2024-03-01", "v": 3}]},
    [{"op": "replace", "path": "/a b", "value": 1}, {"op": "move", "from": "/x", "path": "/y"},
     {"op": "copy", "from": "/x", "path": "/z"}, {"op": "remove", "path": "/q"}, {"op": "test", "path": "", "value": {}},
     {"op": "add", "path": '/"q', "value": [1, "a"]}],
]


def api_docs():
    """De vraies reponses d'API, deja dans les vecteurs de l'arbre indente."""
    path = REPO / "sdk" / "typescript" / "test" / "tree_indented_vectors.json"
    return [v["data"] for v in json.loads(path.read_text())["encode"]]


# ------------------------------------------------------------ resultats

def outcome(fn, *args):
    try:
        out = fn(*args)
    except Exception:  # noqa: BLE001 -- tout refus compte, quel qu'il soit
        return {"error": True}
    if not js_safe(out):
        return None
    return {"value": out, "json": dumps(out)}


def mutants(text, r, n):
    pool = ' "#:>=[]{}?\\|-.,!@01x\n'
    out = []
    for _ in range(n):
        t = text
        op = r.randrange(6)
        lines = t.split("\n")
        if op == 0 and t:
            i = r.randrange(len(t))
            t = t[:i] + t[i + 1:]
        elif op == 1:
            i = r.randrange(len(t) + 1)
            t = t[:i] + r.choice(pool) + t[i:]
        elif op == 2 and len(lines) > 1:
            i = r.randrange(len(lines))
            t = "\n".join(lines[:i] + [lines[i]] + lines[i:])
        elif op == 3 and len(lines) > 1:
            i = r.randrange(len(lines))
            t = "\n".join(lines[:i] + lines[i + 1:])
        elif op == 4 and len(t) > 1:
            i = r.randrange(len(t) - 1)
            t = t[:i] + t[i + 1] + t[i] + t[i + 2:]
        else:
            i = r.randrange(len(t) + 1)
            t = t[:i] + r.choice(["  ", "\t", "?", "\"", "- ", "> "]) + t[i:]
        out.append(t)
    return out


HAND = [
    ("serie", "@serie _[3] t de=2026-1-5 pas=86400 format=%Y-%m-%d : v\n1\n2\n3"),
    ("serie", "@serie _[3] t de=2026-12-31 pas=86400 format=%Y-%m-%d : v\n1\n2\n3"),
    ("serie", "@serie _[2] t de=10 pas=-5 : v\n1\n2"),
    ("serie", "@serie _[2] t de=10 pas=+5 : v\n1\n2"),
    ("serie", "@serie _[2] t de=10 pas=5_0 : v\n1\n2"),
    ("serie", "@serie _[2] t de=true pas=5 : v\n1\n2"),
    ("serie", "@serie _[2] t de=1.5 pas=5 : v\n1\n2"),
    ("serie", "@serie _[0] t de=\"x\" pas=5 : v"),
    ("serie", "@serie _[2] t de=\"x\" pas=5 : v\n1\n2"),
    ("serie", "@serie _[2] t pas=5 : v\n1\n2"),
    ("serie", "@serie _[2] t de=1 : v\n1\n2"),
    ("serie", "@serie _[2] t de=10:00 pas=60 format=%H:%M : v\n1\n2"),
    ("serie", "@serie _[2] t de=\"2026-01-01 10\" pas=3600 format=\"%Y-%m-%d %H\" : v\n1\n2"),
    ("serie", "@serie _[2] t de=2026-02-30 pas=1 format=%Y-%m-%d : v\n1\n2"),
    ("serie", "@@ a=1 b=\"x y\"\n@serie m[3] t de=0 pas=1 : v w\n1 2\n3 4 z=5\n. "),
    ("graphe", "@noeuds nodes[1]: id\nn1\n@aretes edges[1] a>b>c:\nx>y>z"),
    ("graphe", "@noeuds nodes[0]:\n@aretes edges[1] source>target: w\nn1>n2 3 k=v"),
    ("graphe", "@noeuds nodes[2]: id\nn1\n@aretes edges[0] source>target:"),
    ("conversation", "@conversation\n#user ! name=x\n#assistant content=\"hi\"\n#tool\n\\#x\n\\\\y"),
    ("conversation", "@@ a=1\n@conversation\n#user\nx"),
    ("conversation", "@messages\ntexte\n#user"),
    ("appels", "@appel\nf(a=1, \"b c\"=[1,2]) id=\"x\""),
    ("appels", "@appel\nf(a=1, a=2)"),
    ("appels", "@appels\nf(a = 1)"),
    ("appels", "@appels\nf()\ng(x=null) name=\"h\""),
    ("appels", "@appel\nf(a=1"),
    ("matrice", "@vecteur 3\n1 2\n3"),
    ("matrice", "@matrice 1x2\n\"a\" null"),
    ("matrice", "@vecteur 1\nNaN"),
    ("mixte", "keywords[2]: id\n  \"a\""),
    ("mixte", "a:\n  - 1\n  - [2]\nb: {\"c\":3}"),
    ("mixte", "[2]: a\n  1\n  2 b=3"),
    ("mixte", "= [1,2]"),
    ("mixte", "\"a b\"[1]: x\n  5"),
    ("changements", "@changements\n~ \"/a b\" 1\n> /a /b\n- /c\n= /d {\"x\": [1, 2]}"),
    ("changements", "@changements\n~ /a"),
    ("changements", "@changements\n- /a extra"),
    ("relationnel", "s>a: 1\ns>b: 2\n2.34.0: 3"),
    ("relationnel", "s>a: 1\ns>a: 2"),
    ("relationnel", "maintainers[3]: name\n  \"a\"\n  \"b\""),
    ("relationnel", "x[2]: a b\n  1 ?\n  ?{\"s\":1} \"z\""),
    ("relationnel", "[2]:\n  - a: 1\n    b: 2\n  - 3"),
    ("relationnel", "Release notes: \"x\"\nk: ?\nj: ?{\"a\":1}"),
    ("relationnel", "a:\n  b: 1\nc: {}"),
    ("relationnel", "a:"),
    ("relationnel", "= ?"),
]


def date_formats(r):
    """Formats de date ecrits a la main (2026-12-21) : drapeaux glibc
    (`-`, `_`, `0`, `#`, `^`), largeur, modificateurs `O` / `E`. Python 3.13
    lit `%#m`, `%-d`, `%Om`... ; les portages doivent faire pareil, a
    l'ecriture (strftime glibc) comme a la lecture (strptime)."""
    import datetime as dt
    flags = ["", "-", "_", "0", "#", "^", "-_", "_0", "0_", "#-", "0-"]
    widths = ["", "0", "1", "2", "3", "5", "10"]
    mods = ["", "", "", "O", "E"]
    base = ["%Y", "-", "%m", "-", "%d", "T", "%H", ":", "%M", ":", "%S"]
    out = []
    for _ in range(1500):
        parts = list(base)
        for k in r.sample([0, 2, 4, 6, 8, 10], r.randint(1, 3)):
            c = parts[k][1] if r.random() < 0.9 else r.choice("%e")
            parts[k] = "%" + r.choice(flags) + r.choice(widths) + r.choice(mods) + c
        if r.random() < 0.2:
            parts.insert(r.randrange(len(parts) + 1), r.choice([" ", "  ", "%%", "%5%", "%-%"]))
        fmt = "".join(parts)
        when = dt.datetime(r.choice([5, 999, 1000, 2026, 9999]), r.randint(1, 12), r.randint(1, 28),
                           r.randint(0, 23), r.randint(0, 59), r.randint(0, 59))
        try:
            de = when.strftime(fmt)
        except ValueError:
            continue
        for d in (de, re.sub(r"\b0(\d)", r"\1", de)):
            step = r.choice([1, 60, 3600, 86400])
            out.append(("serie", f"@serie s[3] t de={F._icell(d, [])} pas={step} format={F._icell(fmt, [])} : v\n1\n2\n3"))
    return out


def main():
    global OUT
    if len(sys.argv) > 2:
        OUT = Path(sys.argv[2]).resolve()
    docs = FIXED + api_docs() + [generated(s) for s in range(N)]
    encode, decode = [], []
    r = random.Random(2026)
    for d in docs:
        if not js_safe(d):
            continue
        entry = {"data": d, "forms": {}}
        for form in FORMS:
            try:
                text = F.ENCODERS[form](d)
            except Exception:  # noqa: BLE001
                entry["forms"][form] = None
                continue
            back = outcome(F.DECODERS[form], text)
            if back is None:
                continue
            back.pop("value", None)
            entry["forms"][form] = {"text": text, **back}
            for t in mutants(text, r, 2):
                o = outcome(F.DECODERS[form], t)
                if o is not None:
                    o.pop("value", None)
                    decode.append({"form": form, "text": t, **o})
            if r.random() < 0.1:
                other = r.choice(FORMS)
                o = outcome(F.DECODERS[other], text)
                if o is not None:
                    o.pop("value", None)
                    decode.append({"form": other, "text": text, **o})
        encode.append(entry)
    for form, text in HAND + date_formats(random.Random(1221)):
        o = outcome(F.DECODERS[form], text)
        if o is not None:
            o.pop("value", None)
            decode.append({"form": form, "text": text, **o})

    diffs, applies = [], []
    for seed in range(max(300, N // 2)):
        rr = random.Random(10_000 + seed)
        a = nested(rr)
        b = nested(rr) if rr.random() < 0.5 else json.loads(json.dumps(a))
        if rr.random() < 0.5 and isinstance(b, dict):
            b[key(rr)] = sval(rr)
        if not (js_safe(a) and js_safe(b)):
            continue
        ops = F.diff(a, b)
        diffs.append({"old": a, "new": b, "ops": dumps(ops), "result": dumps(F.apply(a, ops))})
        bad = [dict(op) for op in ops]
        for _ in range(rr.randint(1, 3)):
            choice = rr.randrange(8)
            path = rr.choice(["", "/0", "/-1", "/9", "/a", "/a/b", "/x y", "/-", "a", "/0/0", "/__proto__", "/+1", "/ 1"])
            op = [{"op": "remove", "path": path}, {"op": "replace", "path": path, "value": sval(rr)},
                  {"op": "add", "path": path, "value": sval(rr)}, {"op": "test", "path": path, "value": sval(rr)},
                  {"op": "move", "from": path, "path": rr.choice(["/m", "/0", "/-"])},
                  {"op": "copy", "from": path, "path": rr.choice(["/m", "/0", "/-"])},
                  {"op": "frob", "path": path, "value": 1}, {"path": path}][choice]
            bad.insert(rr.randint(0, len(bad)), op)
        o = outcome(F.apply, a, bad)
        if o is not None:
            o.pop("value", None)
            applies.append({"doc": a, "ops": bad, **o})
    for doc, ops in [({"a": 1}, [{"op": "test", "path": "/a", "value": True}]),
                     ({"a": [1, {"b": 2}]}, [{"op": "test", "path": "/a", "value": [1.0, {"b": 2}]}]),
                     ([1, 2, 3], [{"op": "add", "path": "/-5", "value": 0}, {"op": "add", "path": "/99", "value": 9}]),
                     ([1, 2, 3], [{"op": "remove", "path": "/-1"}]),
                     ({"a": "abc"}, [{"op": "replace", "path": "/a/b", "value": 1}]),
                     ({"a": 1}, [{"op": "remove", "path": ""}]),
                     ({"a": 1}, [{"op": "move", "from": "", "path": "/b"}])]:
        o = outcome(F.apply, doc, ops)
        if o is not None:
            o.pop("value", None)
            applies.append({"doc": doc, "ops": ops, **o})

    out = {"encode": encode, "decode": decode, "diff": diffs, "apply": applies}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=None, separators=(",", ":")) + "\n")
    ok = sum(1 for e in encode for f in e["forms"].values() if f)
    no = sum(1 for e in encode for f in e["forms"].values() if f is None)
    print(f"{OUT} : {len(encode)} documents, {ok} encodages, {no} refus, {len(decode)} lectures, "
          f"{len(diffs)} diff, {len(applies)} apply")


if __name__ == "__main__":
    main()
