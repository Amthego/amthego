#!/usr/bin/env python3
"""
make_auto_vectors.py -- vecteurs du AMTHE polymorphe (choose_format,
encode_auto, decode_auto, et les formes complet, arbre_ids, objets, strict),
pour que le SDK TypeScript choisisse la meme forme, ecrive le meme texte et
relise les memes valeurs que le SDK Python (2026-12-21).

    python3 scripts/make_auto_vectors.py   # -> sdk/typescript/test/auto_vectors.json
    python3 scripts/make_auto_vectors.py 3000 /tmp/v.json

Contenu :
  docs    chaque document : ses formes sans perte (texte de chacune), sa sorte,
          la forme choisie sans tache, pour « lire » et pour « ecrire » (forme
          et tokens estimes), ou un refus ;
  decode  des textes encode_auto abimes et des textes ecrits a la main :
          la valeur relue par decode_auto, ou un refus.

Memes exclusions que make_formes_vectors.py (nombres et cles que JavaScript
ecrit ou ordonne autrement).
"""
import json
import random
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "sdk" / "python"))
sys.path.insert(0, str(REPO / "scripts"))
import amthe_compact as C  # noqa: E402
import make_formes_vectors as MF  # noqa: E402

OUT = REPO / "sdk" / "typescript" / "test" / "auto_vectors.json"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 400
ALL = list(C.FORMS_RELATIONS) + list(C.FORMS_DOCUMENT)


def relations(seed):
    r = random.Random(seed)
    words = ["agent_a", "role:finance", "wipe_db", "refund", "audit_open", "a b", "x,y", "z]", 'q"t', "", "100",
             "é", "#h", "l1\nl2", "true", "MUST"]
    out = []
    for _ in range(r.randint(1, 6)):
        k = r.randrange(5)
        if k == 0:
            out.append({"type": "ROLE", "subject": r.choice(words[:3]), "object": r.choice(["finance", "ops", "a b"])})
        elif k == 1:
            out.append({"type": "STATE", "subject": r.choice(["audit_open", "kyc", "a b"]),
                        "object": r.choice(["true", "false", "peut-etre"])})
        elif k == 2:
            rule = {"type": "PERFORM", "subject": r.choice(words[:3]), "object": r.choice(["wipe_db", "refund", "x y"]),
                    "modality": r.choice(["MUST", "MUST_NOT", "MAY", "FORBID"])}
            for attr, vals in (("amount_above", ["100", "5.5", "abc"]), ("if_fact", ["audit_open", "a b"]),
                               ("unless_fact", ["kyc"]), ("reason", ["trace", "a, b", "x]"]), ("priority", ["3"])):
                if r.random() < 0.3:
                    rule[attr] = r.choice(vals)
            out.append(rule)
        else:
            rel = {"type": r.choice(["ORDER", "order_line", "LINK"]), "subject": r.choice(words),
                   "object": r.choice(words)}
            for _ in range(r.randint(0, 2)):
                rel[r.choice(["status", "qty", "note", "block", "x y"])] = r.choice(words)
            out.append(rel)
    return out


TABULAR = [
    {"orders": [{"id": f"o{i}", "client": f"c{i % 3}", "total": 10 * i + 0.5,
                 "lines": [{"item": f"it{j}", "qty": j + 1} for j in range(2)]} for i in range(4)]},
    {"teams": [{"id": "t1", "lead": "a", "members": [{"name": "x", "role": "dev"}, {"name": "y", "role": "ops"}]},
               {"id": "t2", "lead": "b", "members": [{"name": "z", "role": "dev"}]}]},
    {"users": [{"id": f"u{i}", "name": f"nom {i}", "age": 20 + i, "admin": i % 2 == 0} for i in range(6)]},
    {"a": [{"id": "x.y", "v": 1}], "b": []},
    {"rows": [{"v": [1, 2]}, {"v": {"k": "~"}}, {"w": "a~"}]},
]

HAND = [
    "#amthe strict\nnom: \"Ada\"\nage: 36\ntags: [\"a\",\"b\"]\npay: ?{\"why\":\"bank\"}",
    "#amthe objets\nnom: Ada Lovelace\nliste:\n  - 1\n  - a: 2\n    b: [x, y]\nvide: {}",
    "#amthe objets\ntexte: |2\n  | ligne 1\n  |",
    "#amthe objets_json\n= [1,2]",
    "#amthe strict\n= |2",
    "#amthe complet\nRELATION [type=ROLE, subject=a, object=b]",
    "RELATION [type=ROLE, subject=a, object=\"x, y\"]\n---END---",
    "@orders[1]: id total\n  o1 5",
    "#amthe arbre_ids\norders[2]#: client\n  o1 c1\n  o2 c2\nlines[1]^: qty\n  o1 3",
    "#amthe arbre_ids\norders[1]#: client\n  o1 c1\nlines[1]^: qty\n  o9 3",
    "#amthe inconnue\nx",
    "pas de forme",
    "  #amthe lignes\nROLE agent_a finance",
    "#amthe symboles\nagent_a !wipe_db >100 -audit_open\nagent_a @finance",
    "#amthe objets\n\"a: b\": 1\n\"\": x",
    "#amthe objets\na: 1\na: 2",
    "#amthe objets\n- - 1\n  - 2",
    "#amthe objets\n-\n  - 1",
    "#amthe strict\na: [1, 2]\nb:\n  - {\"c\": 1}\n  - 2",
    "#amthe serie\n@serie _[2] t de=10 pas=5 : v\n1\n2",
]


def outcome(fn, *args):
    try:
        out = fn(*args)
    except Exception:  # noqa: BLE001
        return {"error": True}
    if not MF.js_safe(out):
        return None
    return {"json": MF.dumps(out)}


def chosen(d, task):
    try:
        form, text, detail = C.choose_format(d, task)
    except Exception:  # noqa: BLE001
        return {"error": True}
    return {"form": form, "text": text, "tokens": detail["tokens"], "fiabilite": detail["fiabilite"]}


def main():
    global OUT
    if len(sys.argv) > 2:
        OUT = Path(sys.argv[2]).resolve()
    docs = (MF.FIXED + TABULAR + MF.api_docs() + [relations(s) for s in range(N // 4)]
            + [MF.generated(s) for s in range(N)])
    out_docs, decode = [], []
    r = random.Random(2027)
    for d in docs:
        if not MF.js_safe(d):
            continue
        cands = C.candidates(d, ALL)
        e = {"data": d, "kind": C.data_kind(d), "candidates": cands,
             "auto": {str(t): chosen(d, t) for t in (None, "lire", "ecrire")}}
        out_docs.append(e)
        for t in (None, "lire", "ecrire"):
            a = e["auto"][str(t)]
            if "form" not in a:
                continue
            text = f"#amthe {a['form']}\n{a['text']}"
            for m in MF.mutants(text, r, 1):
                o = outcome(C.decode_auto, m)
                if o is not None:
                    decode.append({"text": m, **o})
    for text in HAND:
        o = outcome(C.decode_auto, text)
        if o is not None:
            decode.append({"text": text, **o})
    OUT.write_text(json.dumps({"docs": out_docs, "decode": decode}, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"{OUT} : {len(out_docs)} documents, {sum(len(e['candidates']) for e in out_docs)} formes sans perte, "
          f"{len(decode)} lectures")


if __name__ == "__main__":
    main()
