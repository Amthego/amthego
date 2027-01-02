"""Lecture de ce que reading.py ne demande pas : listes filles, texte fait de l'identifiant du parent, comptes, sommes, et
champ absent ou nul.

    python3 scripts/tree_v2_bench/relations.py make    # -> cache/relations_tasks.json, puis ask.mjs comme pour reading.py
    python3 scripts/tree_v2_bench/relations.py score   # -> relations.json

Meme regle que reading.py : memes donnees et memes questions pour chaque format, precedees de sa consigne reelle."""
import json
import random
import sys

from reading import CACHE, HERE, NAMES, TOWNS, WORDS, clean, different, documents, right

FORMATS = ("json", "toon", "names", "columns")
KINDS = {"fille": "case d'une ligne fille", "parent": "texte fait de l'id du parent", "modele": "texte fait de l'id",
         "compte": "compter les filles", "somme": "additionner les filles", "retrouver": "retrouver le parent",
         "valeur": "valeur, champs parfois absents", "null": "champ nul", "absent": "champ absent"}


def word(r, a=10, b=99):
    return f"{r.choice(WORDS)}-{r.randint(a, b)}"


def orders(r):
    skus, rows, q = different(lambda: word(r), 7), [], []
    for i in different(lambda: f"O-{r.randint(1000, 9999)}", 6):
        rows.append({"id": i, "client": r.choice(NAMES), "status": r.choice(["paid", "open", "late"]),
                     "url": f"https://shop.hub.io/{i}/summary",
                     "lines": [{"sku": s, "qty": r.randint(1, 9), "price": round(r.uniform(2, 90), 2),
                                "link": f"https://shop.hub.io/{i}/{s}"} for s in r.sample(skus, r.randint(2, 4))]})
    pick = [(o, x) for o in rows for x in o["lines"]]
    r.shuffle(pick)
    for o, x in pick[:3]:
        q.append(("fille", f"In order {o['id']}, what is the qty of {x['sku']}? Reply with the value only.", str(x["qty"])))
    for o, x in pick[3:5]:
        q.append(("parent", f"In order {o['id']}, what is the link of {x['sku']}? Reply with the value only.", x["link"]))
    for o in rows[1:3]:
        q.append(("modele", f"What is the url of order {o['id']}? Reply with the value only.", o["url"]))
    for o in rows[2:4]:
        q.append(("compte", f"How many lines does order {o['id']} have? Reply with the number only.", str(len(o["lines"]))))
    for o in (rows[0], rows[4]):
        q.append(("somme", f"What is the total qty of order {o['id']}, all its lines added up? Reply with the number only.",
                  str(sum(x["qty"] for x in o["lines"]))))
    o, x = next((o, x) for o, x in pick if sum(y["price"] == x["price"] for _, y in pick) == 1)
    q.append(("retrouver", f"Which order has a line with price {x['price']}? Reply with the order id only.", o["id"]))
    return {"orders": rows}, q


def projects(r):
    """Trois niveaux, et des taches nommees d'apres leur projet."""
    rows, q, n = [], [], iter(different(lambda: r.randint(100, 999), 40))
    for p in different(lambda: r.choice(WORDS), 4):
        rows.append({"id": p, "lead": r.choice(NAMES), "tasks": [
            {"id": f"T{next(n)}", "state": r.choice(["open", "done", "stuck"]), "branch": f"work/{p}/{r.choice(WORDS)}",
             "steps": [{"name": s, "hours": r.randint(1, 9)} for s in r.sample(["design", "code", "test", "review", "ship"], r.randint(2, 4))]}
            for _ in range(r.randint(2, 3))]})
    tasks = [(p, t) for p in rows for t in p["tasks"]]
    r.shuffle(tasks)
    for _, t in tasks[:3]:
        s = r.choice(t["steps"])
        q.append(("fille", f"In task {t['id']}, how many hours is the step {s['name']}? Reply with the number only.", str(s["hours"])))
    for _, t in tasks[3:5]:
        q.append(("parent", f"What is the branch of task {t['id']}? Reply with the value only.", t["branch"]))
    for p in rows[1:3]:
        q.append(("compte", f"How many tasks does project {p['id']} have? Reply with the number only.", str(len(p["tasks"]))))
    for _, t in tasks[1:3]:
        q.append(("somme", f"What is the total of hours of task {t['id']}, all its steps added up? Reply with the number only.",
                  str(sum(s["hours"] for s in t["steps"]))))
    for p, t in tasks[2:5]:
        q.append(("retrouver", f"Which project has the task {t['id']}? Reply with the project id only.", p["id"]))
    return {"projects": rows}, q


def contacts(r):
    """email parfois absent, phone parfois nul, note rarement la."""
    rows, q = [], []
    for k, i in enumerate(different(lambda: f"C-{r.randint(100, 999)}", 10)):
        name = r.choice(NAMES)
        rows.append({"id": i, "name": name, "city": r.choice(TOWNS), "email": f"{name.lower()}{k}@hub.io",
                     "phone": f"514-555-{r.randint(1000, 9999)}", "note": word(r)})
    for o in r.sample(rows, 4):
        del o["email"]
    for o in r.sample(rows, 4):
        o["phone"] = None
    for o in r.sample(rows, 7):
        del o["note"]
    pool = [(o, k) for o in rows for k in ("email", "phone", "note")]
    r.shuffle(pool)
    for kind in ("valeur", "null", "absent"):
        same = [(o, k) for o, k in pool if kind == ("absent" if k not in o else "null" if o[k] is None else "valeur")]
        for o, k in same[:4]:
            q.append((kind, f"What is the {k} of {o['id']}? Reply with the value only. Reply null if it is null, and absent if "
                            f"{o['id']} has no {k} field.", kind if kind != "valeur" else o[k]))
    return {"contacts": rows}, q


def data():
    """{table|graine: (document, [(genre, question, reponse)])}"""
    return {f"{make.__name__}|{seed}": make(random.Random(seed)) for seed in (3, 4) for make in (orders, projects, contacts)}


def good(answer, kind, want):
    return clean(answer).lower() == want if kind in ("null", "absent") else right(answer, want)


def main():
    docs = data()
    if sys.argv[1] == "make":
        tasks = []
        for k, by in documents({k: x for k, (x, _) in docs.items()}).items():
            by = {f: by[f] for f in FORMATS}
            tasks += [{"id": f"{k}|{','.join(f for f in by if by[f] == t)}", "doc": t, "q": [q for _, q, _ in docs[k][1]], "max": 48}
                      for t in dict.fromkeys(by.values())]
        CACHE.mkdir(parents=True, exist_ok=True)
        (CACHE / "relations_tasks.json").write_text(json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
        print(f"{len(tasks)} textes, {sum(len(t['q']) for t in tasks)} questions -> {CACHE / 'relations_tasks.json'}")
        return
    out = {}
    for path in sorted(HERE.glob("relations_*.jsonl")):
        model, got = path.stem[len("relations_"):], {}
        for line in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            k, formats = r["id"].rsplit("|", 1)
            got.setdefault(k, {}).update({f: r["a"] for f in formats.split(",")})
        for k, by in got.items():
            if set(by) < set(FORMATS):
                continue                                   # une table ne compte que si chaque format a repondu
            for f in FORMATS:
                for a, (kind, _, want) in zip(by[f], docs[k][1], strict=True):
                    c = out.setdefault(kind, {}).setdefault(f, {}).setdefault(model, [0, 0])
                    c[0] += good(a, kind, want)
                    c[1] += 1
    (HERE / "relations.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    models = sorted({m for by in out.values() for x in by.values() for m in x})
    for f in FORMATS:
        print(f"\n{f:9}", *(f"{m[:13]:>14}" for m in models), "          TOUS")
        for kind in [*KINDS, None]:
            c = [[sum(x) for x in zip(*(out[k][f].get(m, [0, 0]) for k in out if kind in (None, k)))] for m in models if out]
            if c and sum(x[1] for x in c):
                print(f"{kind or 'TOTAL':9}", *(f"{x[0]:>8}/{x[1]:<5}" for x in c), f"{100 * sum(x[0] for x in c) / sum(x[1] for x in c):>12.0f} %")


if __name__ == "__main__":
    main()
