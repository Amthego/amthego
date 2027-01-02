"""Ou ecrire une valeur que toutes les lignes ont : devant les colonnes, derriere, ou sur chaque ligne ? Et avec des exceptions ?

    python3 scripts/tree_v2_bench/common_value.py make     # -> cache/common_value_tasks.json, puis ask.mjs par modele
    python3 scripts/tree_v2_bench/common_value.py score    # lit common_value_<modele>.jsonl -> common_value.json

Les trois tables de la famille D de reading.py. On demande le meme champ pour chacune des douze lignes : d'abord un champ
pareil partout, puis un champ qui a deux exceptions."""
import json
import sys

import reading
from amthe_tree2 import _GUIDE, decode_tree_v2, encode_tree_v2

HERE, TASKS = reading.HERE, reading.CACHE / "common_value_tasks.json"
FIELDS = {"invoices": ("country", "status"), "logs": ("region", "retry"), "lots": ("origin", "grade")}
VARIANTS = ("commune, derrière les colonnes", "commune, devant les colonnes", "commune, sur chaque ligne",
            "avec exceptions, devant les colonnes", "avec exceptions, sur chaque ligne")


def write(rows, name, field, where):
    """La table, son champ `field` ecrit a l'endroit dit ; les autres sont des colonnes ou des valeurs communes."""
    head, *body = encode_tree_v2({name: rows}).split("\n")
    at, _, names = head.partition(" ")
    names = names.split(" ")
    texts = [o[field] if isinstance(o[field], str) else json.dumps(o[field]) for o in rows]
    usual = max(texts, key=texts.count)
    if field in names:                                              # une colonne : on l'enleve des lignes
        k = [x for x in names if "=" not in x].index(field)         # aucune valeur de ces tables n'a d'espace
        names.remove(field)
        body = [" ".join(w for j, w in enumerate(x.split(" ")) if j != k) for x in body]
    else:
        names.remove(f"{field}={usual}")
    if where == "ligne":
        names, body = names + [field], [f"{x} {t}" for x, t in zip(body, texts)]
    else:
        names = [f"{field}={usual}", *names] if where == "devant" else [*names, f"{field}={usual}"]
        body = [x if t == usual else f"{x} {field}={t}" for x, t in zip(body, texts)]
    text = "\n".join([" ".join([at, *names]), *body])
    assert decode_tree_v2(text) == {name: rows}, text
    rules = ["", "table"] + (["named"] if where != "ligne" and len(set(texts)) > 1 else [])
    rules += ["except" if "named" in rules else "common"] if "=" in text.split("\n")[0] else []
    return "\n".join({"common": "`c=v` on an `@` line: every item has it.", **dict(_GUIDE)}[r] for r in rules) + "\n\n" + text, texts


def tasks():
    out = []
    for key, x in reading.data().items():
        if key[0] != "D":
            continue
        (name, rows), = x.items()
        for v in VARIANTS:
            field = FIELDS[name][v.startswith("avec")]
            doc, want = write(rows, name, field, v.split(", ")[1].split(" ")[0].replace("sur", "ligne"))
            out.append({"id": f"{name}|{v}", "doc": doc, "max": 24, "want": want,
                        "q": [f"What is the {field} of {o['id']}? Reply with the value only." for o in rows]})
    return out


if __name__ == "__main__":
    if sys.argv[1] == "make":
        TASKS.parent.mkdir(parents=True, exist_ok=True)
        TASKS.write_text(json.dumps(tasks(), ensure_ascii=False), encoding="utf-8")
        sys.exit(print(TASKS))
    want, got = {t["id"]: t["want"] for t in tasks()}, {v: {} for v in VARIANTS}
    for path in sorted(HERE.glob("common_value_*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            c = got[r["id"].split("|")[1]].setdefault(path.stem[len("common_value_"):], [0, 0])
            c[0] += sum(map(reading.right, r["a"], want[r["id"]]))
            c[1] += len(r["a"])
    (HERE / "common_value.json").write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8")
    for v, by in got.items():
        print(f"{v:38}", *(f"{m} {a}/{n}" for m, (a, n) in by.items()), " total", sum(a for a, _ in by.values()), "/", sum(n for _, n in by.values()))
