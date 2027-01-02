#!/usr/bin/env python3
"""
make_tree_v2_vectors.py -- vecteurs communs de l'arbre v2 : les SDK TypeScript, Go, Java et Rust ecrivent exactement
ces textes, et lisent, refusent et expliquent exactement comme le SDK Python (2027-01-02). Leur mode d'emploi, pour une
autre implementation : conformance/tree_v2/README.md.

    python3 scripts/make_tree_v2_vectors.py                 # -> conformance/tree_v2/vectors.json
    python3 scripts/make_tree_v2_vectors.py 5000 /tmp/v.json 7   # autres documents (graine 7), pour un essai plus long :
    AMTHE_TREE_V2_VECTORS=/tmp/v.json npm test              # lu par les tests des quatre SDK

Exclus de l'ecriture (le texte differerait, pas la valeur) : les nombres a virgule entiers (1.0) ou en notation
exponentielle, et les cles qui ressemblent a des entiers (JavaScript les place en premier).
"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "sdk" / "python"))
import amthe_tree2 as t2  # noqa: E402
import test_amthe_tree2 as tests  # noqa: E402
from amthe_compact import CompactError  # noqa: E402
from amthe_guard import args_sha256  # noqa: E402
from make_tree_indented_vectors import TRAPS, nb, portable  # noqa: E402

DOCS = int(sys.argv[1]) if len(sys.argv) > 1 else 260
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else REPO / "conformance" / "tree_v2" / "vectors.json"
SEED = int(sys.argv[3]) if len(sys.argv) > 3 else 2027


def read(text, lenient=False):
    """(valeur, avertissements), ou None si le texte est refuse."""
    warnings = []
    try:
        return t2.decode_tree_v2(text, lenient=lenient, warnings=warnings), len(warnings)
    except CompactError:
        return None


# Morceaux de ligne ou d'en-tete, glisses a la place d'un mot : ils menent a des refus qu'un caractere abime n'atteint pas.
ODD = """. - ? [] {} {x} [1 2 {1 2} {a=1 o={} o.y.z={} a={} a=b{}c a={} a={a} a={b}/{key} a={^a} a={^o.x}- a="{b}" a={{}} a={ a=} a=- a=null
a="1" a="x y" key key={} key=1 key={key} x{y} x{y{z}} x{y=1} x{} x} b.c=1 b.c={a} b=1 "a b" "a" a> b>c "a>" @a @a[1] @a[] @a{} @a{1}[2] @a[1]^b
@[1] @{1} @= @ @@ @@= @end a=1 b=2 1 1.0 -0 1e5 01 true null a:b {a:1} [a,b] ^ ^a ={ =[ a=[ a={b=1} a={b=1}x ?{a=1} ?{ a=?{}""".split()


def damage(r, text, other):
    """Un texte abime : coupe, un caractere enleve ou change, un mot echange, glisse, double ou enleve."""
    i, how = r.randrange(len(text)), r.randrange(8)
    if how < 3:
        return text[:i] + ["", text[i + 1:], r.choice('"[]{}^=,:>.@ -\n\\?\t\r0e') + text[i + 1:]][how]
    words = re.split("([ \n])", text)                         # mots et separateurs, un sur deux
    w = r.randrange(0, len(words), 2)
    new = r.choice(ODD) if how < 6 else r.choice(re.split("[ \n]", other)) if how == 6 else r.choice(["", words[w] + " " + words[w]])
    words[w] = new if r.random() < .6 else words[w] + r.choice(" \n") + new
    return "".join(words)


def plain_numbers(v):
    """Les nombres de la valeur tiennent-ils exactement dans un nombre JavaScript ?"""
    if isinstance(v, (list, dict)):
        return all(map(plain_numbers, v.values() if isinstance(v, dict) else v))
    return not isinstance(v, (int, float)) or abs(v) < 2 ** 53


def main():
    docs = TRAPS + [tests.ORDERS, t2.TREE_V2_DEMO, t2.decode_tree_v2(tests.written_in("docs/AMTHE_MASTER.md"))]
    docs += [nb.gen(kind, 6, 3) for kind in nb.KINDS]
    docs += [json.loads(f.read_text()) for f in sorted((REPO / "scripts" / "real_data").glob("*.json"))]
    docs += [x for x, _ in ((d, t) for t, d in tests.FORMS)]
    docs += [{n: [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}] for n in ("end", "endpoints", "send")}, {"end": {"end": [{"a": 1}, {"a": 2}]}}]
    g = tests.Gen(SEED)
    docs = [d for d in docs if portable(d)]
    while len(docs) < DOCS:
        x = g.doc()
        if portable(x) and len(json.dumps(x)) < 2500:
            docs.append(x)
    encode = [{"data": d, "sha256": args_sha256(d), **{level: t2.encode_tree_v2(d, level) for level in t2.LEVELS}} for d in docs]

    texts = [t for t, _ in tests.FORMS] + [t for t, _ in tests.REFUSED] + [t for t, _, _ in tests.LENIENT]
    texts += ["@a[1] x\n1\n@end", "@ a=1\n@end \n\n", "@= 5\n@end", "@end", "@a[1] x\n1\n @end", "@a[1] x\n1\n@end\n@end", "@end\n@a[1] x\n1",
              "@a[1] x\n1\n@end 1", "@a[2] x\n1\n@end", "@end[1] x\n1\n@end", '@"end"[1] x\n1\n@end end=1', "@= 5\n@end a=1"]
    texts += ["@a[1] x\n@k[2]^a y\n1\n 1\n 2\n@m{1} key z\nu 1\n@b.c[1] x\n@k[1]^b.c y\n1\n 1\n@end" + foot for foot in (
        " a=1 k=3 m=1 b.c=1", "\ta=1\t", " a=2", " k=2", " a=1 a=1", " z=0", " z=1", " a=01", " a=", " =1", ' "a"=1', " a=x", " b.c=2",
        " a = 1", " a=1 m", " a=1.0", ' a="1"')]
    texts += tests.BY_GEMINI
    texts += ["@ a=1\n@ b=2\n@c[1] x\n1", "@ a=1\n\n@ b=2", "@ a=1\n@ a=2", "@ a=1\n@c[1] x\n1\n@b=2", "@ a=1\n@c[1] x\n1\n@ b=2"]
    last = "a"
    while len(texts) < 2 * DOCS:
        text = t2.encode_tree_v2(g.rows(2, 5) if g.r.random() < .7 else g.doc(), g.r.choice(t2.LEVELS))
        if len(text) < 600:
            texts.append(damage(g.r, text, last))
            last = text
    decode = []
    for text in texts:
        strict, lenient = read(text), read(text, True)
        if all(r is None or plain_numbers(r[0]) for r in (strict, lenient)):
            v = {"text": text}
            if strict:
                v["data"] = strict[0]
            if lenient:
                v["lenient"], v["warnings"] = lenient
            decode.append(v)
    guide, seen = [{"text": None, "guide": t2.tree_v2_guide()}], set()
    for i, e in enumerate(encode):                                       # les premiers, puis chaque autre choix de regles
        for level in t2.LEVELS:
            said = t2.tree_v2_guide(e[level])
            if said not in seen or i < 60 and level == "max":
                guide.append({"text": e[level], "guide": said})
            seen.add(said)

    rows = [f'"{k}":[\n' + ",\n".join(json.dumps(v, ensure_ascii=False, separators=(",", ":")) for v in part) + "\n]"
            for k, part in (("encode", encode), ("decode", decode), ("guide", guide))]
    OUT.write_text("{" + ",\n".join(rows) + "}\n")
    print(f"{len(encode)} documents, {len(decode)} textes a lire ({sum('data' in v for v in decode)} acceptes, "
          f"{sum('lenient' in v for v in decode)} en mode tolerant), {len(guide)} consignes -> {OUT}, "
          f"{OUT.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
