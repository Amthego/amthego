"""Tests de amthe_tree2 (arbre v2) : sans perte, jamais confondu avec la v1, refus clairs, textes pieges bornes."""
import contextlib
import json
import math
import random
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

import amthe_compact as c
import amthe_tree2 as t2
from amthe_compact import CompactError
from amthe_tree2 import LEVELS, MISS, decode_tree_v2, encode_tree_v2, is_tree_v2, tree_v2_guide

REPO = Path(__file__).resolve().parents[2]
ORDERS = {"statut": "actif", "commandes": [
    {"id": "c1", "client": "Anne Roy", "total": 12.5, "livraison": {"ville": "Laval", "code": "H7A"}, "devise": "CAD",
     "url": "https://x.io/c/c1"},
    {"id": "c2", "client": "Cote", "total": 8, "livraison": {"ville": "Levis", "code": "G6V"}, "devise": "USD",
     "url": "https://x.io/c/c2"},
    {"id": "c3", "client": "Morin", "total": 4, "devise": "CAD", "url": "https://x.io/c/c3"},
    {"id": "c4", "client": "Gagnon", "total": 31, "devise": "CAD", "url": "https://x.io/c/c4"},
    {"id": "c5", "client": "Roy", "total": 2, "livraison": {"ville": "Gaspe", "code": "G4X"}, "devise": "CAD",
     "url": "https://x.io/c/c5"}]}


def same(a, b):
    """Egalite JSON stricte, sans rien emprunter a l'encodeur : 1, 1.0 et true different, 0.0 et -0.0 aussi."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_the_documented_example():
    assert encode_tree_v2(ORDERS, "columns") == """\
@ statut=actif
@commandes[5] url=https://x.io/c/{id} id client total livraison{ville code} devise
c1 "Anne Roy" 12.5 {Laval H7A} CAD
c2 Cote 8 {Levis G6V} USD
c3 Morin 4 - CAD
c4 Gagnon 31 - CAD
c5 Roy 2 {Gaspe G4X} CAD"""
    for level in LEVELS:
        assert same(decode_tree_v2(encode_tree_v2(ORDERS, level)), ORDERS)


# --- documents aleatoires, pleins de valeurs qui ressemblent a la syntaxe ---------------------------------------------
NASTY = ["", "-", ".", "null", "true", "false", "?", "?{a}", "?{a=1}", "|2", "/3", "@x", "@@", "@[2]", "a=b", "a.b=c",
         "x=[1", "x={", "y={a", "{}", "{a}", "{{a}}", "a}b", "a{b", "[1]", "[a b]", '"', 'a"b', "\\", "\\n", "a\\", " ",
         " a", "a ", "a  b", "\n", "a\nb", "| a", "\t", "\r", "\u00a0", "\u2028", "é", "日本", "😀", "007", "1e5", "-0",
         "+1", "1.", ".5", "0x1", "NaN", "a,b", "a:b", "a>b", "a> b", "^a", "key", "#", "$unknown", "{name}", "x{}y",
         "https://x.io/a?b=[1]&c={d}", "{}{}", "]", "}", "[", "{", "=", "==", "a=", "=a", "'", "`", "x\x00y", "\x1f"]
KEYS = ["id", "name", "url", "user", "key", "a", "b", "c", "a.b", "a b", "é", "", "-", ".", "x=y", "@type", "#", "[0]",
        "{k}", '"', "n>", "tags", "items", "meta", "null", "true", "0", "12", "$unknown", "__proto__", "^", ",", ":", "?",
        "|", "/2", "日", "k\n"]


def real(r):
    """Un nombre a virgule : n'importe quel double, un nombre ordinaire, ou un double a mi-chemin entre ses deux ecritures
    les plus courtes (1397524057064040.25), que les langages n'arrondissent pas tous du meme cote."""
    k = r.random()
    if k < .3:
        x = struct.unpack("<d", r.randbytes(8))[0]
        return x if math.isfinite(x) else .5
    return round(r.uniform(-999, 999), r.randint(1, 6)) if k < .6 else r.randrange(-2 ** 53, 2 ** 53) / 2 ** r.randint(1, 60)


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)

    def word(self):
        return "".join(self.r.choice("abcdef") for _ in range(self.r.randint(2, 7)))

    def scalar(self):
        r, k = self.r, self.r.random()
        if k < .3:
            return r.choice(NASTY)
        if k < .55:
            return self.word() + r.choice(["", " " + self.word()])
        if k < .75:
            return r.choice([r.randint(-5, 3000), 0, 1, 1.0, 1.5, -0.0, 1e21, 1e-7, 123456789012345678901, real(r), real(r)])
        return r.choice([True, False, None, r.choice(NASTY) + r.choice(NASTY)])

    def value(self, d):
        r, k = self.r, self.r.random()
        if d <= 0 or k < .6:
            return self.scalar()
        if k < .68:
            return [self.value(d - 1) for _ in range(r.randint(0, 3))]
        if k < .78:
            return {r.choice(KEYS): self.value(d - 1) for _ in range(r.randint(0, 3))}
        if k < .8:
            return {"$unknown": r.choice([{}, {"sigma": .3}, {"a b": "x y"}, 3])}
        if k < .92:
            return self.rows(d - 1)
        names = [r.choice(KEYS) if r.random() < .3 else self.word() for _ in range(5)]
        if k < .96:
            return dict(zip(names, self.rows(d - 1)))
        return {n: self.rows(d - 1, 3) for n in names[:r.randint(1, 3)]}

    def rows(self, d, most=6):
        """Liste d'objets semblables : constantes, champs faits d'autres champs, debuts communs, objets imbriques."""
        r = self.r
        keys = r.sample(KEYS, r.randint(1, 6))
        base, make = {k: self.value(d) for k in keys}, {}
        for k in keys:
            m = r.random()
            if m < .2:
                make[k] = lambda o, v=base[k]: v
            elif m < .35:
                ref, pre, post = r.choice(keys), r.choice(["", "http://x/", "F-", "{", "a b "]), r.choice(["", "/", "}", " z"])
                make[k] = lambda o, ref=ref, pre=pre, post=post: pre + str(o.get(ref, "?")) + post
            elif m < .45:
                make[k] = lambda o, pre=r.choice(["2026-11-", "x/", "{", ""]), post=r.choice(["", "", "px", "0Z", " kg", "é"]): (
                    pre + str(r.randint(0, 99)) + post)
            elif m < .6:
                make[k] = lambda o: r.choice([self.word(), r.randint(0, 50)])
            elif m < .75 and isinstance(base[k], dict):
                make[k] = lambda o, v=base[k]: {a: (b if r.random() < .5 else self.scalar()) for a, b in v.items()
                                                if r.random() < .9}
            else:
                make[k] = lambda o: self.value(d)
        out = []
        for _ in range(r.randint(1, most)):
            o = {}
            for k in keys:
                if r.random() < .88:
                    o[k] = make[k](o)
            out.append(o if r.random() < .95 else {})
        return out

    def doc(self):
        r = self.r
        k = r.randrange(4)
        return (self.rows(3, 8) if k == 0 else self.value(4) if k == 1 else {"l": self.rows(2, 9), "m": self.value(3)}
                if k == 2 else {r.choice(KEYS): self.value(3) for _ in range(r.randint(0, 5))})


@pytest.mark.parametrize("seed", range(4))
def test_round_trip_keeps_everything(seed):
    g = Gen(seed)
    for _ in range(400):
        x = g.doc()
        for level in LEVELS:
            text = encode_tree_v2(x, level)
            assert same(decode_tree_v2(text), x), (level, x, text)


def test_keys_and_cited_fields_in_odd_places():
    """Cas trouves en relisant l'encodeur (2027-01-02) : une cle « 1e999 », et un champ cite avale par un objet en ligne."""
    odd = {"1e999": {"a": "xx", "b": 1}, "b": {"a": "yy", "b": 2}, "007": {"a": "007", "b": 3}, "true": {"a": "true", "b": 4}}
    rows = [{"o": {"far": "k%d" % i, "near": i} if i % 4 == 0 else {"near": i}, "p": {"url": "https://x.io/k%d" % i}}
            if i % 2 == 0 else {"o": {"near": i}} for i in range(16)]
    nested = [{"id": i, "o": {"ref": "r%d" % i} if i % 3 else {}, "l": [{"u": "http://x/r%d/%d" % (i, j)} for j in range(3)]}
              for i in range(9)]
    numbers = [[{"a": x} for x in (y, y, y, z, y)] for y in (1, 0.0, 1e5) for z in (1.0, -0.0, 100000, True, 10 ** 30)]
    for data in (odd, rows, nested, *numbers):
        for level in LEVELS:
            assert same(decode_tree_v2(encode_tree_v2(data, level)), data)


def written_in(name):
    """Le seul arbre v2 d'une page du depot."""
    texts = [x for x in re.findall("```\n(@.*?)\n```", (REPO / name).read_text(encoding="utf-8"), re.S) if is_tree_v2(x)]
    assert len(texts) == 1, name
    return texts[0]


# Ecrit par Gemini a partir d'un exemple (2027-01-02) : tel quel, puis avec ses deux regles entre guillemets.
_GEMINI = (REPO / "conformance" / "tree_v2" / "ia" / "ecrit_par_gemini.txt").read_text(encoding="utf-8")
BY_GEMINI = [_GEMINI, re.sub(r"(?m)^(c\d dure )(.*)$", r'\1"\2"', _GEMINI)]


def test_a_text_written_by_gemini():
    """Deux cases contiennent une espace sans guillemets : refuse, a la bonne ligne. Avec les guillemets, tout est juste, comptes
    compris."""
    for lenient in (False, True):
        with pytest.raises(CompactError, match=r"line 37: 'name=value' expected: '85\)'"):
            decode_tree_v2(BY_GEMINI[0], lenient=lenient)
    data = decode_tree_v2(BY_GEMINI[1], end=True)
    assert [k for k, v in data.items() if isinstance(v, list)] == [
        "sources", "télémétrie", "messages", "étapes", "faits", "droits", "contraintes"]
    assert data["contraintes"][0]["regle"] == "le(valeur, 85)" and data["étapes"][1]["contrôles"] == [
        {"heure": "02:30", "résultat": {"$unknown": {"cause": "evenement"}}}]
    assert decode_tree_v2(encode_tree_v2(data)) == data


def test_every_example_of_the_specification_is_true():
    shape = []
    for name in ("AMTHE_ARBRE_V2_SPEC.md", "AMTHE_TREE_V2_SPEC_EN.md"):
        page = (REPO / "docs" / name).read_text(encoding="utf-8")
        pairs = re.findall("```amthe2\n(.*?)\n```\n\n```json\n(.*?)\n```", page, re.S)
        assert len(pairs) == page.count("```amthe2") > 8
        for text, data in pairs:
            assert same(decode_tree_v2(text), json.loads(data)), text
        shape.append(re.findall(r"^(?:## \d+|\||\d\.)", page, re.M))
    assert shape[0] == shape[1]                                          # memes sections, tableaux et regles dans les deux langues
    for name in ("AGENTS.md", "docs/REFERENCE.md", "docs/AMTHE_MASTER.md"):      # la, exactement ce que l'encodeur ecrit
        assert encode_tree_v2(decode_tree_v2(written_in(name))) == re.sub("\n@end .*$", "", written_in(name)), name


def test_the_published_vectors_are_what_this_code_writes():
    """conformance/tree_v2 : textes, lectures, refus, avertissements, consignes et empreintes du code d'aujourd'hui."""
    from amthe_guard import args_sha256
    vectors = json.loads((REPO / "conformance" / "tree_v2" / "vectors.json").read_text(encoding="utf-8"))
    for v in vectors["encode"]:
        for level in LEVELS:
            assert encode_tree_v2(v["data"], level) == v[level]
            assert args_sha256(decode_tree_v2(v[level])) == args_sha256(v["data"]) == v["sha256"]
    for v in vectors["decode"]:
        for name, lenient in (("data", False), ("lenient", True)):
            said = []
            try:
                assert same(decode_tree_v2(v["text"], lenient=lenient, warnings=said), v[name]), v["text"]
                assert not lenient or len(said) == v["warnings"], v["text"]
            except CompactError:
                assert name not in v, v["text"]
    for v in vectors["guide"]:
        assert tree_v2_guide(v["text"]) == v["guide"]


def test_the_conformance_program_sees_a_wrong_implementation(tmp_path):
    folder = REPO / "conformance" / "tree_v2"
    good = (folder / "adapter.py").read_text(encoding="utf-8").replace("Path(__file__).resolve().parents[2]", f"Path({str(REPO)!r})")
    wrong = {"lit 1.0 comme 1": ("print(json.dumps(answer))", "print(json.dumps(answer).replace('.0,', ','))"),
             "refuse moins": ('q.get("lenient", False)', "True"), "perd null": ("print(json.dumps(answer))", "print(json.dumps(answer).replace('null', '0'))"),
             "ecrit toujours pareil": ('q["level"]', '"columns"')}
    out = {}
    for name, (a, b) in {"juste": ("", ""), **wrong}.items():
        assert a in good
        (tmp_path / "a.py").write_text(good.replace(a, b) if a else good, encoding="utf-8")
        r = subprocess.run([sys.executable, str(folder / "check.py"), "--write", sys.executable, str(tmp_path / "a.py")], capture_output=True, text=True)
        out[name] = r.returncode, r.stdout
    assert [code for code, _ in out.values()] == [0, 0, 1, 1, 0]
    assert "kept apart" in out["juste"][1] and "780 with the text of the SDKs" in out["juste"][1]
    assert "the same number here" in out["lit 1.0 comme 1"][1] and "must be refused" in out["refuse moins"][1]
    assert "780 of 780 documents written without loss" in out["ecrit toujours pareil"][1] and "780 with" not in out["ecrit toujours pareil"][1]


def test_the_reading_test_for_large_models_and_its_grader():
    """conformance/tree_v2/ia : les fichiers sont ceux du script, une reponse juste vaut 40/40 meme decoree, une fausse est vue."""
    sys.path.insert(0, str(REPO / "scripts" / "tree_v2_bench"))
    import ia
    for hard in (True, False):
        d, q = ia.le_test(hard)
        for form in ("columns", "json"):
            assert (ia.DIR / f"{'dur_' * hard}{form}.txt").read_text(encoding="utf-8") == ia.texte(d, q, form)
        assert len({t for _, t, _ in q}) == len(q) == (60 if hard else 40)
        right = [want for _, _, want in q]
        assert all(ok for *_, ok in ia.noter("\n\n".join(f"* {w}" for w in right), q))               # des puces, sans numero
    for line in ("{i}. {w}", "{i}) {w}.", "**{i}.** `{w}`", "{i} : « {w} »", "- {i}. **{w}**", "{i}. [{w}]({w})", "{i}.{w}"):
        said = "Voici :\n\n" + "\n".join(line.format(i=i, w=w) for i, w in enumerate(right, 1))
        assert all(ok for *_, ok in ia.noter(said, q)), line
    assert ia.propre("12,50") == ia.propre("12.5") and ia.propre("Payée") == ia.propre("payee") and ia.propre("nul") != ia.propre("null")
    wrong = [f"{i}. {w if i != 7 else 'USD'}" for i, w in enumerate(right, 1) if i != 9]
    assert [i for i, (*_, ok) in enumerate(ia.noter("\n".join(wrong), q), 1) if not ok] == [7, 9]
    lost = ["boutique.ca" if w.startswith("https://") else w for w in right]                           # le lien perdu a la copie
    assert [ok for *_, ok in ia.noter("\n".join(f"{i}. {w}" for i, w in enumerate(lost, 1)), q)] == [
        None if w == "boutique.ca" else True for w in lost]


def test_the_mcp_proxy_writes_it_with_only_the_rules_it_uses():
    from amthe_mcp_proxy import compact_result
    data = {"orders": [{"id": f"o{i}", "n": i + 0.0, "url": f"https://x.io/orders/o{i}"} for i in range(12)]}
    texts = [json.dumps(data), json.dumps([1]), "plain text", json.dumps({"$unknown": 1})]
    out, saved = compact_result({"content": [{"type": "text", "text": x} for x in texts]}, level="columns")
    legend, tree = out["content"][0]["text"].split("\n", 1)
    assert same(decode_tree_v2(tree), data) and tree.startswith("@orders[12] url=https://x.io/orders/{id} id n\n")
    assert legend == "[" + " ".join(x for k, x in t2._GUIDE if k in ("", "model")) + "]"
    assert saved == len(texts[0]) - len(legend) - 1 - len(tree) and [x["text"] for x in out["content"][1:]] == texts[1:]


def test_a_shared_end_may_be_a_unit_but_never_a_piece_of_a_word():
    rows = [{"w": f"{n}px", "t": f"2026-11-{n}T00:00:00Z", "ref": f"Q{n}", "odd": f"{n}\u0131", "mix": u} for n, u in
            ((12, "7cm"), (15, "9cm"), (17, "xcm"), (28, "cm"))]
    text = encode_tree_v2(rows, "max")
    assert text.split("\n")[:2] == ["@[4] w={}px t=2026-11-{}T00:00:00Z w t ref odd mix", "12 12 Q12 12\u0131 7cm"]
    assert decode_tree_v2(text) == rows


def test_the_two_versions_are_never_confused(monkeypatch):
    """Un lecteur v1 refuse tout texte v2 ; le lecteur actuel reconnait les deux."""
    g, v1, v2 = Gen(7), [], []
    docs = [g.doc() for _ in range(300)]
    docs += [{"tree": [{"id": 1, "tree": [{"id": 2, "tree": [{"id": 3}]}]}]}, {"a": [{"l": [{"x": 1}]}], "b": [{"l": [{"x": 2}]}]},
             {"l": [{"x": 1}], "a": [{"l": [{"x": 2}]}]}, {"a": [{}]}, {"a": [], "b": {}}, [], {}, [[]], [{}], None, "x", ""]
    for x in docs:
        v2.append((x, encode_tree_v2(x, g.r.choice(LEVELS))))
        try:
            v1.append((x, c.encode_tree_indented(x, counts=g.r.choice(["head", "end", "line"]), root_lines=g.r.random() < .3)))
        except CompactError:
            continue
    for x, text in v2:
        assert is_tree_v2(text), text
        assert same(c.decode_tree_indented(text), x), text
    for x, text in v1:
        assert not is_tree_v2(text), text
    monkeypatch.delitem(c._DECODERS, "arbre2")
    for x, text in v2:
        with pytest.raises(CompactError):
            c.decode_tree_indented(text)


def test_it_is_the_form_arbre2_of_encode_auto():
    text = c.encode_auto(ORDERS, forms=["arbre2"])
    assert text.startswith("#amthe arbre2\n@ statut=actif\n") and c.decode_auto(text) == ORDERS
    assert "arbre2" not in c.choose_format(ORDERS)[2]["tokens"]      # jamais choisie sans la demander


def test_it_never_costs_more_than_v1_on_real_answers():
    total = {"json": 0, "v1": 0, "v2": 0}
    for f in sorted((REPO / "scripts" / "real_data").glob("*.json")):
        d = json.loads(f.read_text())
        text = encode_tree_v2(d, "columns")
        assert same(decode_tree_v2(text), d)
        cost = {"json": c.estimate_tokens(json.dumps(d, ensure_ascii=False, separators=(",", ":"))),
                "v1": c.estimate_tokens(c.encode_tree_indented(d)), "v2": c.estimate_tokens(text)}
        assert cost["v2"] <= 1.03 * cost["v1"], (f.name, cost)
        for k, n in cost.items():
            total[k] += n
    assert total["v2"] < 0.9 * total["v1"] and total["v2"] < 0.8 * total["json"], total


# --- ce que chaque ecriture veut dire ---------------------------------------------------------------------------------
FORMS = [
    ("@= 5", 5),
    ("@= [a 2 {b=c d=null}]", ["a", 2, {"b": "c", "d": None}]),
    ("@= [a,2,{b:c,d:null}]", ["a", 2, {"b": "c", "d": None}]),                                  # ecriture v1
    ('@ a=1 b="x y" "c d"=? e={f=1}', {"a": 1, "b": "x y", "c d": {"$unknown": {}}, "e": {"f": 1}}),
    ("@a[] x y\n1 -\n- 2 z=3", {"a": [{"x": 1}, {"y": 2, "z": 3}]}),
    ("@a[1] x y\n1\u00a02 \x0b", {"a": [{"x": "1\u00a02", "y": "\x0b"}]}),                       # seuls espace et tabulation separent
    ("@a[3] x y=5\n1\n2 y=6\n3 y=-", {"a": [{"x": 1, "y": 5}, {"x": 2, "y": 6}, {"x": 3}]}),
    ("@a[2] n u=/p/{n}?q={{1}}\n7\n- u=8", {"a": [{"n": 7, "u": "/p/7?q={1}"}, {"u": 8}]}),
    ('@a[1] n i={n} t="{n}"\n7', {"a": [{"n": 7, "i": 7, "t": "7"}]}),                           # valeur, ou son texte
    ("@a[5] n u=/{n}\n1.0\n1e5\n-0\n0.00001\ntrue", {"a": [                                     # un nombre comme il est ecrit
        {"n": 1.0, "u": "/1.0"}, {"n": 1e5, "u": "/1e5"}, {"n": 0, "u": "/-0"}, {"n": 1e-5, "u": "/0.00001"}, {"n": True}]}),
    ("@a[2] u=/{o.x}\no.x=7\no={x=7}", {"a": [{"o": {"x": 7}, "u": "/7"}, {"o": {"x": 7}}]}),   # pas dans un objet en ligne
    ('@a[2] "a b" c={"a b"} d=x{"a b"}\n5\n6', {"a": [{"a b": 5, "c": 5, "d": "x5"}, {"a b": 6, "c": 6, "d": "x6"}]}),
    ('@a[2] id u="see {id}, \\"{id}\\"" v="{{id}}"\n5\n6', {"a": [
        {"id": 5, "u": 'see 5, "5"', "v": "{id}"}, {"id": 6, "u": 'see 6, "6"', "v": "{id}"}]}),
    ("@a[2] d d=2026-{}Z\n01\n-", {"a": [{"d": "2026-01Z"}, {}]}),
    ("@a[2] o{x y} o.z=1\n{1 2}\n{3 - z=4}", {"a": [{"o": {"x": 1, "y": 2, "z": 1}}, {"o": {"x": 3, "z": 4}}]}),
    ("@a[3] o{x} o.z=1\n-\nnull\n{}", {"a": [{}, {"o": None}, {"o": {}}]}),                      # aucune regle ne s'applique
    ("@a[2] x o.z=1\n1\n2 o=-", {"a": [{"x": 1, "o": {"z": 1}}, {"x": 2}]}),
    ("@a{2} key n=1 k={key}\n07\n8 n=2", {"a": {"07": {"n": 1, "k": "07"}, "8": {"n": 2, "k": 8}}}),
    ("@a{2} key key=5 u=/{key}\na\nb", {"a": {"a": {"key": 5, "u": "/a"}, "b": {"key": 5, "u": "/b"}}}),   # la cle de la ligne
    ("@a{2}[3] key n\nx 1\nx 2\ny 3", {"a": {"x": [{"n": 1}, {"n": 2}], "y": [{"n": 3}]}}),
    ("@a[2] id\n@b.c[2]^a n u={^id}/{n}\n9\n 1\n 2\n8", {"a": [
        {"id": 9, "b": {"c": [{"n": 1, "u": "9/1"}, {"n": 2, "u": "9/2"}]}}, {"id": 8}]}),
    ("@a[1] id\n@b[1]^a n\n@c[1]^a n\n9\n c> 1\n b> 2", {"a": [{"id": 9, "c": [{"n": 1}], "b": [{"n": 2}]}]}),
    ("@a[3]^.,a id\n1\n 2\n  3", {"a": [{"id": 1, "a": [{"id": 2, "a": [{"id": 3}]}]}]}),        # recursion
    ("@a[2] t=[]\n@t[1]^a x\n.\n.\n 5", {"a": [{"t": []}, {"t": [{"x": 5}]}]}),                   # une liste remplace
    ("@a[1] x\n1\n@b.c[1] y\n2", {"a": [{"x": 1}], "b": {"c": [{"y": 2}]}}),
]


@pytest.mark.parametrize("text, data", FORMS)
def test_what_each_form_means(text, data):
    assert same(decode_tree_v2(text), data)
    for level in LEVELS:
        assert same(decode_tree_v2(encode_tree_v2(data, level)), data)


REFUSED = [
    ("@a[2] x\n1", "2 rows announced, 1 written"),
    ("@a{2} key x\nk 1", "2 rows announced"),
    ("@a{2}[2] key x\nk 1\nk 2", "2 keys announced, 1 written"),
    ("@a[1] x y\n1", "value missing for y"),
    ("@a[] x y\n1 2\n.", "value missing for x"),                                                 # « . » : pas de case
    ("@a[] o{x y}\n{x=5}", "value missing for o.x"),
    ("@a[1] x\n1 2", "'name=value' expected"),
    ("@a[1] x\n1 x=2", "field written twice"),
    ("@a[1] x\n1 y=2 y=3", "field written twice"),
    ("@a[1] x x\n1 2", "column declared twice"),
    ("@a[1] x y=1 y=2\n1", "rule written twice"),
    ("@a[1] x y={}\n1", "no cell for '{}'"),
    ("@a[1] x o.y.z={}\n1", "no cell for '{}'"),
    ("@a[1] x x.y={}\n1", "no cell for '{}'"),
    ("@a[1] x x={}{}\n1", "stands alone"),
    ("@a[1] x y={x\n1", "'}' expected in a rule"),
    ("@a[1] x y=" + "{x}" * 9 + "\n1", "more than 8 references"),
    ("@a[1] x y=\n1", "value expected"),
    ("@a[1] x\n1 y=", "value expected"),
    ("@a[1] o{}\n{}", "object without columns"),
    ("@a[1] o{x\n{1}", "unbalanced"),
    ("@a[1] x: y\n1 2", "unreadable column"),
    ("@a x\n1", "unreadable header"),
    ("@a[" + "9" * 5000 + "] x\n1", "unreadable header"),
    ("@a[-1] x\n1", "unreadable header"),
    ("@a[2", "unreadable header"),
    ("@a[2]{3} x\n1", "unreadable header"),
    ("@a[2]^ x\n1", "unreadable header"),
    ("@a[2]^b, x\n1", "unreadable header"),
    ("@a[2]^b^c x\n1", "unreadable header"),
    ("@a[1] x o=[1]y\n1", "unexpected text next to a value"),
    ('@a[1] x\n"a"b', "unexpected text next to a value"),
    ('@a[1] x y=a"b c"\n1', "unexpected text next to a value"),
    ('@a[1] x y="a"b\n1', "unexpected text next to a value"),
    ('@a[1] x\n12"ab c"', "unexpected text next to a value"),
    ('@a{1} key\nk"b"', "unexpected text next to a value"),
    ("@a[1] o{x y}\n{1 2}x", "unexpected text next to a value"),
    ("@a[1] o{x y}\n{1 2}x}", "unexpected text next to a value"),
    ("@a[1] x o=?{x}\n1", "'name=value' expected"),
    ("@a{1} x\n1", "first column 'key' expected"),
    ("@a{2} key x\nk 1\nk 2", "key written twice"),
    ("@a[1] x\n 1", "without a parent"),
    ("@a[1] x\n1\n 2", "no child list declared"),
    ("@b[1]^a x\n1", "child list without its parent"),
    ("@a[1] x\n@b[1]^a y\n@c[0]^a z\n1\n 2", "'name>' expected"),
    ("@a[1] x\n@a[1]^a y\n1", "list declared twice"),
    ("@a[0]\n@a[0]", "field written twice"),
    ("x 1", "no list declared"),
    ("@= 1\n@= 2", "stands alone"),
    ("@= [1 2", "']' expected"),
    ('@= "abc', "unclosed quotes"),
    ("@= 1e999", "number too large"),
    ("@a[1] x\n{b=1 b=2}", "field written twice"),
    ("@a[1] x\n1\n@ b=1", "root fields come first"),
    ("@ a=1 a=2", "field written twice"),
    ("@ a", "'name=value' expected"),
    ("@ ", "'name=value' expected"),
    ("@", "'name=value' expected"),
    ("@a[1] id b=1 c={b}/{id}\n1", "given by another rule"),
    ("@a[1] id c={id}/ d={c}/\n1", "given by another rule"),
    ("@a[1] id b=1\n@c[1]^a u={^b}/{^id}\n1\n .", "given by another rule"),
    ("@= -" + "9" * 4301, "number too large"),
    ("@= " + "[" * 101 + "]" * 101, "nested deeper than 100"),
    ("@[] " + "a{" * 200, "nested deeper than 100"),
    ("@[] " + ".".join("a" * 300) + "=1", "nested deeper than 100"),
]


@pytest.mark.parametrize("text, error", REFUSED)
def test_refusals_say_why(text, error):
    with pytest.raises(CompactError) as e:
        decode_tree_v2(text)
    assert error in str(e.value)


def test_several_root_lines_add_up_before_any_table():
    assert same(decode_tree_v2("@ a=1\n\n@ b=2\n@c[1] x\n1"), {"a": 1, "b": 2, "c": [{"x": 1}]})
    for text, error in (("@ a=1\n@ a=2", "field written twice"), ("@ a=1\n@c[1] x\n1\n@b=2", "line 4: unreadable header")):
        with pytest.raises(CompactError, match=error):
            decode_tree_v2(text)


LENIENT = [
    ("@a[9] x\n1\n2", {"a": [{"x": 1}, {"x": 2}]}, 1),
    ("@a[2] x y z\n1\n2 3 w=4", {"a": [{"x": 1}, {"x": 2, "y": 3, "w": 4}]}, 2),
    ("@a[1] x\n@b[2]^a y\n1\n    2\n    3", {"a": [{"x": 1, "b": [{"y": 2}, {"y": 3}]}]}, 0),
    ("@a[1] x\n1 y=", {"a": [{"x": 1, "y": ""}]}, 1),
]


def test_lenient_reading_says_what_it_accepted():
    for text, data, n in LENIENT:
        warnings = []
        assert same(decode_tree_v2(text, lenient=True, warnings=warnings), data) and len(warnings) == n, warnings


def test_damaged_texts_are_refused_or_read_never_crash():
    g = Gen(11)
    for _ in range(600):
        text = encode_tree_v2(g.rows(3, 8), g.r.choice(LEVELS))
        i = g.r.randrange(len(text))
        for bad in (text[:i], text[:i] + g.r.choice('"[]{}^=,:>.@ -\n\\?') + text[i + 1:]):
            for lenient in (False, True):
                try:
                    decode_tree_v2(bad, lenient=lenient)
                except CompactError:
                    continue


def test_hostile_texts_cost_little():
    bombs = ["@[] " + " ".join(f"a{i}=1" for i in range(6000)) + "\n" + ".\n" * 25000,
             "@[] " + " ".join(f"a.x{i}=1" for i in range(5000)) + "\n" + "a=-\n" * 12000,
             "@[] z " + " ".join(f"a{i}={{z}}{{z}}{{z}}{{z}}{{z}}{{z}}{{z}}{{z}}" for i in range(1500)) + "\n" + "x" * 50000]
    for text in bombs:
        t0 = time.perf_counter()
        with pytest.raises(CompactError, match="too much data"):
            decode_tree_v2(text, max_expanded=5_000_000)
        assert time.perf_counter() - t0 < 5
    assert len(decode_tree_v2("@[] a=1 b=2\n" + ".\n" * 1000, max_expanded=10 ** 6)) == 1000


def test_only_json_is_written():
    deep = 1
    for _ in range(101):
        deep = [deep]
    for bad in (float("nan"), float("inf"), {"a": float("-inf")}, {1: 2}, {"a": {1, 2}}, [object()], deep, -10 ** 4300):
        with pytest.raises(CompactError):
            encode_tree_v2(bad)
    with pytest.raises(CompactError, match="unknown level"):
        encode_tree_v2({}, "turbo")


def test_the_guide_explains_only_what_cannot_be_guessed():
    """Une consigne plus longue coute des tokens et fait moins bien lire (docs/BENCHMARK_ARBRE_V2.md)."""
    def rules(x, level="columns"):
        said = tree_v2_guide(encode_tree_v2(x, level)).split("\n")
        assert said == [text for _, text in t2._GUIDE if text in said]
        return " ".join(k for k, text in t2._GUIDE if k and text in said)
    assert rules(5) == rules({}) == rules([{"a": 1, "b": 2}, {"a": 3, "b": 4}]) == ""
    assert rules([{"a": "-", "b": "x=1"}, {"a": "c - d", "b": "{y=2} ? [3]"}]) == ""                # des textes, pas des regles
    assert rules([{"a": 1, "b": 2}, {"a": 3}, {"a": 5, "b": 6}, {"a": 5, "b": 7}]) == "missing"
    assert rules(ORDERS) == "missing object model"
    assert rules(ORDERS, "names") == "model"
    assert rules(t2.TREE_V2_DEMO) == "missing object child model"
    assert rules(t2.TREE_V2_DEMO, "names") == ""
    assert rules({"m": {k: {"at": f"2026-11-{n}T00:00:00Z", "b": [1]} for k, n in zip("wxyz", (12, 15, 17, 28))}}, "max") == "part"
    page = [{"id": f"p{i}", "u r": {"l": f"https://x.io/p{i}"}, "n": i} for i in range(5)]
    assert rules(page) == "model"
    assert rules(page[:4] + [{**page[4], "u r": {"l": "-"}}]) == "except model"                      # une ligne contredit l'en-tete
    assert rules(page[:4] + [{**page[4], "l2": 1}]) == "model"                                       # celle-ci ajoute un champ
    demo = tree_v2_guide()
    assert [text for _, text in t2._GUIDE if text in demo.split("\n")] == [text for _, text in t2._GUIDE]
    assert json.dumps(t2.TREE_V2_DEMO, separators=(",", ":")) in demo
    assert same(decode_tree_v2(demo[demo.index("is written:\n") + 12:]), t2.TREE_V2_DEMO)


def test_speed_on_a_large_document():
    r = random.Random(1)
    rows = [{"id": i, "name": r.choice(["ada", "bob", "eve"]) + str(i), "url": f"https://x.io/{i}", "country": "CA",
             "at": f"2026-{r.randint(1, 12):02d}-01T00:00:00Z", "addr": {"city": r.choice("abc"), "zip": f"H{i % 9}A"},
             "amount": r.random(), "tags": ["x", "y"]} for i in range(5000)]
    t0 = time.perf_counter()
    assert decode_tree_v2(encode_tree_v2(rows)) == rows
    assert time.perf_counter() - t0 < 10
    sparse = [{f"k{i}": i, "a": 1} for i in range(4000)]               # un champ different par ligne
    t0 = time.perf_counter()
    assert decode_tree_v2(encode_tree_v2(sparse)) == sparse
    assert time.perf_counter() - t0 < 10


def test_marks_stay_private():
    assert MISS not in (None, "-") and "amthe_tree2" in sys.modules


def test_the_published_measures_are_the_raw_results():
    """docs/BENCHMARK_ARBRE_V2.md est exactement ce que report.py ecrit depuis les resultats bruts ; les gains du proxy
    (AGENTS.md) sont ceux du code d'aujourd'hui, legende comprise."""
    sys.path[:0] = [str(REPO / "scripts" / "tree_v2_bench"), str(REPO / "scripts")]
    import report
    import tool_result_compaction
    assert report.PAGE.read_text(encoding="utf-8") == report.page()
    rows, text = tool_result_compaction.measure(), (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert rows == json.loads((REPO / "scripts" / "tool_result_compaction.json").read_text(encoding="utf-8"))
    for kind in {(r["group"], r["style"]) for r in rows}:
        before, after = (sum(r[k] for r in rows if (r["group"], r["style"]) == kind) for k in ("before", "after_v2"))
        assert f" {before:,} |" in text and f"| {after:,} (−{100 - 100 * after / before:.0f} %" in text, kind


def test_a_small_model_reads_a_list_on_the_line_of_its_parent():
    """Niveau « names » : pas de table fille, et rien dans l'en-tete quand une ligne porte une liste. Un petit modele perd le
    parent d'une ligne fille, et repond l'adresse qu'il voit au lieu de celle a composer (docs/BENCHMARK_ARBRE_V2.md)."""
    def orders(**more):
        return [{"id": f"o{i}", "url": f"https://x.io/o{i}", "n": i, "at": i, **more} for i in range(3)]
    assert encode_tree_v2(orders(), "names").startswith("@[3] url=https://x.io/{id} id n at\no0 0 0\n")
    assert encode_tree_v2(orders(l=[{"k": "a", "q": 1}, {"k": "b"}]), "names").startswith(
        "@[3] id url n\no0 https://x.io/o0 0 at=0 l=[{k=a q=1} {k=b}]\n")
    for x in ([{"id": 1, "a": [{"id": 2, "a": [{"id": 3}]}]}], [{"b": {"a": [{"id": 1}], "c": 2}}, {"b": {"a": [{"id": 2}]}}],
              [{"m": {k: {"a": 1, "b": [{"c": 1}]} for k in "xyz"}}]):
        for data in (x, {"a": x}, {"b": {"a": x}}):                     # une liste fille peut porter le nom de sa table
            for level in LEVELS:
                text = encode_tree_v2(data, level)
                assert same(decode_tree_v2(text), data), text
                assert ("^" in text) == (level != "names"), text


def test_the_last_line_end_turns_any_cut_into_an_error():
    """Chaque table annonce ses lignes, mais rien n'annonce les tables : coupe entre deux tables, un texte est accepte. La
    ligne @end ferme ce trou, pour qui l'exige."""
    table = [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    master = decode_tree_v2(written_in("docs/AMTHE_MASTER.md"))
    for data in (ORDERS, master, {"a": table, "end": table, "endpoints": table, "send": table}, {"end": {"x": table}, "b": 1}, {"a": 1}, 5, []):
        for level in LEVELS:
            text = encode_tree_v2(data, level)
            whole = text + "\n@end"
            assert same(decode_tree_v2(whole), data) and same(decode_tree_v2(whole + " \n\n", end=True), data)
            assert tree_v2_guide(whole) == tree_v2_guide(text)
            for i in range(len(whole)):
                for lenient in (False, True):
                    with pytest.raises(CompactError, match="may be cut"):
                        decode_tree_v2(whole[:i], lenient=lenient, end=True)
    parts = encode_tree_v2(master).split("\n@droits")
    assert "droits" not in decode_tree_v2(parts[0])                     # sans @end : accepte, et il manque une table
    counts = "\n@end messages=4 essais=3 droits=3"                        # les comptes, comme en v1 : verifies
    assert decode_tree_v2("\n@droits".join(parts) + counts) == master
    for i in range(len("\n@droits".join(parts) + counts)):                 # coupe dans les comptes : lu, et rien ne manque
        with contextlib.suppress(CompactError):
            assert decode_tree_v2(("\n@droits".join(parts) + counts)[:i], end=True) == master
    for text in (parts[0] + counts, "\n@droits".join(parts) + counts.replace("4", "5"), "\n@droits".join(parts) + "\n@end rien=1"):
        with pytest.raises(CompactError, match="rows announced"):
            decode_tree_v2(text)


def test_a_header_value_is_true_for_every_row():
    """Quatre petits modeles, 36 questions chacun (2027-01-02) : une valeur commune est mieux lue devant les colonnes
    (100 justes) que derriere (89), et moins bien que sur chaque ligne (120). Avec des exceptions sur les lignes, ils repondent
    l'exception. Donc : devant, sans exception, et pas du tout au niveau « names ». Le lecteur accepte tout le reste."""
    rows = [{"id": i, "pays": "Canada", "etat": "paye"} for i in range(20)]
    assert encode_tree_v2(rows, "names").startswith("@[20] id pays etat\n0 Canada paye\n")
    for level in LEVELS[1:]:
        assert encode_tree_v2(rows, level).startswith("@[20] pays=Canada etat=paye id\n0\n")
    rows[3]["etat"] = "retard"
    for level in LEVELS[1:]:
        assert encode_tree_v2(rows, level).startswith("@[20] pays=Canada id etat\n0 paye\n")
    del rows[5]["pays"]
    assert encode_tree_v2(rows).startswith("@[20] id pays etat\n0 Canada paye\n")
    for head in ("@[3] id n etat=paye", "@[3] etat=paye id n", "@[3] id etat=paye n"):
        assert decode_tree_v2(head + "\n0 7\n1 8 etat=retard\n2 9 etat=-") == [
            {"id": 0, "n": 7, "etat": "paye"}, {"id": 1, "n": 8, "etat": "retard"}, {"id": 2, "n": 9}]
