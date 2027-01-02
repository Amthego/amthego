"""Lecture par de petits modeles locaux : memes donnees fictives et memes questions, un format a la fois.

    python3 scripts/tree_v2_bench/reading.py make                # -> cache/reading_tasks.json
    node scripts/tree_v2_bench/ask.mjs <modele.gguf> <cache>/reading_tasks.json scripts/tree_v2_bench/reading_<modele>.jsonl
    python3 scripts/tree_v2_bench/reading.py score              # -> reading.json

Quatre familles de tables, trois tables chacune, douze questions par table (dix « lire une case », deux « retrouver la
ligne ») : W, douze colonnes simples ; G, des objets imbriques ; D, des valeurs presque toujours pareilles ; T, des
adresses faites d'autres champs. Une reponse est juste si elle est exactement la valeur (casse et guillemets a part).
Deux niveaux qui ecrivent le meme texte ne sont demandes qu'une fois : l'identifiant les nomme tous (« T|users|names,columns »).
Chaque texte est precede de sa consigne reelle : rien pour le JSON, une phrase pour TOON, `tree_guide()` pour la v1,
`tree_v2_guide(texte)` pour la v2. « columns_long », « columns_sans » : le texte du niveau `columns`, avec la premiere
consigne (elle expliquait aussi ce qui se devine), et sans aucune consigne. Reponse gloutonne (temperature 0)."""
import collections
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sdk" / "python"))
import amthe_compact  # noqa: E402
import amthe_tree2  # noqa: E402

CACHE = Path(os.environ.get("AMTHE_BENCH_CACHE", Path.home() / ".cache" / "amthe_tree_v2_bench"))
NAMES = ("Tremblay Gagnon Roy Cote Bouchard Gauthier Morin Lavoie Fortin Ouellet Pelletier Belanger Levesque Bergeron Leblanc "
         "Paquette Girard Simard Boucher Caron Beaulieu Cloutier Poirier Fournier").split()
TOWNS = ("Laval Gatineau Longueuil Sherbrooke Levis Trois-Rivieres Terrebonne Repentigny Brossard Drummondville Granby Blainville "
         "Rimouski Victoriaville Mirabel Shawinigan").split()
WORDS = ("amber birch cobalt delta ember falcon granite harbor indigo juniper karma lotus maple nectar onyx prairie quartz raven "
         "summit timber umber velvet willow zephyr").split()


def day(r):
    return f"2026-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"


def sha(r):
    return "".join(r.choice("0123456789abcdef") for _ in range(7))


def different(make, n):
    out = []
    while len(out) < n:
        x = make()
        if x not in out:
            out.append(x)
    return out


def table(n, spec):
    """spec : {colonne: (valeur au hasard, toutes differentes ?)}"""
    cols = {k: different(f, n) if unique else [f() for _ in range(n)] for k, (f, unique) in spec.items()}
    return [{k: cols[k][i] for k in spec} for i in range(n)]


def wide(r):
    yield "orders", table(10, {
        "id": (lambda: f"O-{r.randint(1000, 9999)}", 1), "client": (lambda: r.choice(NAMES), 1),
        "city": (lambda: r.choice(TOWNS), 0), "ordered": (lambda: day(r), 1),
        "product": (lambda: r.choice(WORDS) + " " + r.choice(["lamp", "chair", "desk", "shelf"]), 1),
        "qty": (lambda: r.randint(1, 40), 0), "price": (lambda: round(r.uniform(5, 400), 2), 1),
        "tax": (lambda: round(r.uniform(1, 60), 2), 1), "total": (lambda: round(r.uniform(50, 4000), 2), 1),
        "status": (lambda: r.choice(["paid", "open", "late", "void"]), 0), "shipped": (lambda: day(r), 1),
        "weight": (lambda: round(r.uniform(.2, 30), 1), 1)})
    yield "servers", table(10, {
        "host": (lambda: r.choice(WORDS) + f"-{r.randint(10, 99)}", 1),
        "zone": (lambda: r.choice(["east", "west", "north", "south"]), 0), "cpu": (lambda: r.randint(1, 99), 1),
        "ram": (lambda: r.randint(1, 99), 1), "disk": (lambda: r.randint(1, 99), 1), "temp": (lambda: r.randint(30, 90), 1),
        "uptime": (lambda: r.randint(100, 9999), 1), "errors": (lambda: r.randint(0, 50), 0),
        "owner": (lambda: r.choice(NAMES), 1), "patched": (lambda: day(r), 1),
        "latency": (lambda: round(r.uniform(1, 90), 1), 1), "port": (lambda: r.randint(1025, 9999), 1)})
    yield "patients", table(10, {
        "chart": (lambda: f"P{r.randint(100, 999)}", 1), "name": (lambda: r.choice(NAMES), 1),
        "age": (lambda: r.randint(18, 95), 1), "height": (lambda: r.randint(145, 199), 1),
        "weight": (lambda: r.randint(45, 130), 1), "pulse": (lambda: r.randint(50, 120), 1),
        "systolic": (lambda: r.randint(95, 180), 1), "diastolic": (lambda: r.randint(55, 110), 1),
        "ward": (lambda: r.choice("ABCDE") + str(r.randint(1, 9)), 1), "admitted": (lambda: day(r), 1),
        "doctor": (lambda: r.choice(NAMES), 0), "glucose": (lambda: round(r.uniform(3.5, 12), 1), 1)})


def grouped(r):
    def issue():
        return {"id": r.randint(1000, 9999), "title": r.choice(WORDS) + " " + r.choice(WORDS),
                "user": {"login": r.choice(NAMES).lower() + str(r.randint(1, 99)), "id": r.randint(10000, 99999),
                         "team": r.choice(WORDS)},
                "base": {"ref": r.choice(WORDS) + "-" + str(r.randint(1, 9)), "sha": sha(r), "ahead": r.randint(1, 60)},
                "opened": day(r)}

    def stop(a, b):
        return {"city": r.choice(TOWNS), "time": f"{r.randint(a, b):02d}:{r.randint(0, 59):02d}", "km": r.randint(1000, 90000)}

    def trip():
        return {"id": f"T{r.randint(100, 999)}", "driver": r.choice(NAMES), "start": stop(5, 11), "end": stop(12, 23),
                "cost": round(r.uniform(20, 900), 2)}

    def part():
        return {"id": r.choice(WORDS) + str(r.randint(10, 99)), "stock": r.randint(1, 500),
                "size": {k: round(r.uniform(1, 99), 1) for k in "xyz"},
                "maker": {"name": r.choice(NAMES), "city": r.choice(TOWNS), "rating": round(r.uniform(1, 5), 1)},
                "price": round(r.uniform(2, 90), 2)}
    for name, make in (("issues", issue), ("trips", trip), ("parts", part)):
        yield name, [make() for _ in range(8)]


def constants(r):
    other = {"currency": "USD", "country": "France", "status": "late", "env": "staging", "region": "us-west", "retry": True,
             "unit": "lb", "origin": "Matane", "grade": "B"}
    for name, common in (("invoices", {"currency": "CAD", "country": "Canada", "status": "paid"}),
                         ("logs", {"env": "production", "region": "ca-east", "retry": False}),
                         ("lots", {"unit": "kg", "origin": "Gaspe", "grade": "A"})):
        rows = [{"id": f"{name[0].upper()}-{r.randint(100, 999)}", "client": r.choice(NAMES), "day": day(r),
                 "amount": round(r.uniform(5, 900), 2), "code": sha(r)} | common for _ in range(12)]
        keys = list(common)
        for k, m in ((keys[0], 1), (keys[2], 2)):
            for i in r.sample(range(12), m):
                rows[i][k] = other[k]
        yield name, rows


def templates(r):
    for name in ("users", "repos", "photos"):
        rows = []
        for _ in range(9):
            login, n = r.choice(NAMES).lower() + str(r.randint(1, 99)), r.randint(10000, 99999)
            m = r.choice(WORDS) + "-" + r.choice(WORDS)
            if name == "users":
                rows.append({"login": login, "id": n, "url": f"https://api.hub.io/users/{login}/repos",
                             "avatar": f"https://img.hub.io/u/{n}?v=4",
                             "joined": f"2026-11-{r.randint(1, 28):02d}T{r.randint(0, 23):02d}:{r.randint(0, 59):02d}Z"})
            elif name == "repos":
                rows.append({"name": m, "stars": n, "clone": f"https://git.hub.io/{m}.git", "home": f"https://{m}.hub.io/docs",
                             "ticket": f"REQ-2026-{r.randint(100, 999)}"})
            else:
                rows.append({"file": m, "size": n, "thumb": f"/var/media/thumbs/{m}.webp", "full": f"/var/media/full/{m}-{n}.jpg",
                             "camera": f"Canon EOS R{r.randint(1, 99)}"})
        yield name, rows


FAMILIES = {"W": wide, "G": grouped, "D": constants, "T": templates}
FORMATS = ("json", "toon", "v1", *amthe_tree2.LEVELS, "columns_long", "columns_sans")


def flat(o):
    return {path: x for k, v in o.items() for path, x in
            (((f"{k}.{a}", b) for a, b in v.items()) if isinstance(v, dict) else [(k, v)])}


def text(v):
    return v if isinstance(v, str) else json.dumps(v)


def questions(rows, seed=5, n=12):
    """[(question, reponse, autres valeurs de la ligne, autres valeurs de la colonne)]"""
    r, rows = random.Random(seed), [{k: text(v) for k, v in flat(o).items()} for o in rows]
    first, *cols = rows[0]
    pool, used, out = [(c, i) for c in cols for i in range(len(rows))], collections.Counter(), []
    r.shuffle(pool)
    for c, i in pool:
        if len(out) < n - 2 and used[c] < -(-(n - 2) // len(cols)):
            used[c] += 1
            out.append((f"What is the {c} of {rows[i][first]}? Reply with the value only.", rows[i][c],
                        list(rows[i].values()), [o[c] for o in rows]))
    for c, i in pool:
        if len(out) < n and sum(x == rows[i][c] for o in rows for x in set(o.values())) == 1:
            out.append((f"Which {first} has {c} {rows[i][c]}? Reply with the {first} only.", rows[i][first], [],
                        [o[first] for o in rows]))
    return out


def data():
    """{famille|table: {table: lignes}} ; les quatre familles a tour de role."""
    made = {f: list(make(random.Random(11))) for f, make in FAMILIES.items()}
    return {f"{f}|{made[f][i][0]}": dict([made[f][i]]) for i in range(3) for f in "DGTW"}


def long_guide(text):
    """La premiere consigne : toutes les regles que le texte emploie, meme celles qui se devinent."""
    heads, rows = ([re.sub('"[^"]*"', '""', x) for x in text.split("\n") if (x[:1] == "@") == h] for h in (True, False))
    named, given = (any(re.search("(^| )[^ {}=]+=", x) for x in part) for part in (rows, heads))
    used = amthe_tree2._features(text) | {"table"} | ({"named"} if named else set()) | ({"except"} if given else set())
    rules = [(k, r if k != "except" or named else r.split(",")[0] + ".") for k, r in amthe_tree2._GUIDE]
    return "\n".join(r for k, r in rules if k in used)


def documents(docs=None):
    """{famille|table: {format: texte donne au modele}}"""
    docs, out = docs or data(), {}
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d, "docs.json"), Path(d, "out.json")
        src.write_text(json.dumps(docs), encoding="utf-8")
        subprocess.run(["node", str(HERE / "rivals.mjs"), str(src), str(dst)], check=True)
        toon = {k: v["toon"]["t"] for k, v in json.loads(dst.read_text(encoding="utf-8")).items()}
    for k, x in docs.items():
        out[k] = {"json": "Data (JSON):\n" + json.dumps(x, ensure_ascii=False, separators=(",", ":")),
                  "toon": "Data is in TOON format (2-space indent, arrays show length and fields).\n\n" + toon[k],
                  "v1": amthe_compact.tree_guide() + "\n\nData:\n" + amthe_compact.encode_tree_indented(x)}
        for level in amthe_tree2.LEVELS:
            t = amthe_tree2.encode_tree_v2(x, level)
            out[k][level] = amthe_tree2.tree_v2_guide(t) + "\n\n" + t
        t = amthe_tree2.encode_tree_v2(x)
        out[k] |= {"columns_long": long_guide(t) + "\n\n" + t, "columns_sans": "Data:\n\n" + t}
    return out


NONE = {"null", "none", "-", "missing", "absent", "n/a", "", "nan"}


def clean(s):
    s = re.sub(r"^(the )?(answer|value)( is)?:?\s*", "", s.strip().split("\n")[0].strip(), flags=re.I).strip().strip("`*").strip()
    return (s[:-1] if s.endswith(".") and not re.search(r"\.\w+\.$", s) else s).strip().strip("\"'`“”").strip()


def right(answer, want, field=""):
    a, w = clean(answer), want.strip()
    m = re.match(r"[\"'`]?([^\s\"'`=:]+)[\"'`]?\s*[=:]\s*(.+)$", a)
    if m and field and m[1].split(".")[-1] == field.split(".")[-1] and a.lower() != w.lower():
        a = clean(m[2])                                    # « champ: valeur »
    if w == "null":
        return a.lower() in NONE
    if a.lower() == w.lower().strip('"'):
        return True
    try:
        return float(a.replace(",", "")) == float(w)
    except ValueError:
        m = re.search(r"(?:is|est|:)\s+[\"`']?(.+?)[\"`']?\.?$", a)
        return bool(m) and m[1].strip().lower() == w.lower()


def score():
    """{(famille, format, modele): [justes, posees, autre colonne, autre ligne]}. Une table ne compte pour un modele que s'il
    a repondu dans tous les formats : chaque format est juge sur les memes questions."""
    asked, out = {k: questions(next(iter(x.values()))) for k, x in data().items()}, {}
    for path in sorted(HERE.glob("reading_*.jsonl")):
        lines, seen = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()], collections.Counter()
        for r in lines:
            key, formats = r["id"].rsplit("|", 1)
            seen[key] += len(formats.split(","))
        for r in lines:
            key, formats = r["id"].rsplit("|", 1)
            if seen[key] < len(FORMATS):
                continue
            got = [0, 0, 0, 0]
            for a, (q, want, row, col) in zip(r["a"], asked[key], strict=True):
                ok = right(a, want, q.split(" of ")[0].split("the ")[-1])
                got[0] += ok
                got[1] += 1
                if not ok:
                    got[2 if any(right(a, x) for x in row) else 3] += any(right(a, x) for x in row + col)
            for f in formats.split(","):
                c = out.setdefault((key[0], f, path.stem[len("reading_"):]), [0, 0, 0, 0])
                c[:] = map(sum, zip(c, got))
    return out


def main():
    if sys.argv[1] == "make":
        asked, tasks = {k: questions(next(iter(x.values()))) for k, x in data().items()}, []
        for k, by in documents().items():
            for t in dict.fromkeys(by.values()):
                tasks.append({"id": f"{k}|{','.join(f for f in by if by[f] == t)}", "doc": t, "q": [q[0] for q in asked[k]], "max": 48})
        CACHE.mkdir(parents=True, exist_ok=True)
        (CACHE / "reading_tasks.json").write_text(json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
        print(f"{len(tasks)} textes, {sum(len(t['q']) for t in tasks)} questions -> {CACHE / 'reading_tasks.json'}")
        return
    s = score()
    models = sorted({m for _, _, m in s})
    from sizes import Tokens
    docs = documents()
    flat = [(k, f, t) for k, by in docs.items() for f, t in by.items()]
    tok = Tokens(("o200k",))
    tokens = {}
    for (k, f, _), n in zip(flat, tok.count([t for _, _, t in flat])["o200k"], strict=True):
        tokens.setdefault(k[0], {}).setdefault(f, []).append(n)           # consigne comprise, une table a la fois
    tok.close()
    rows = ",\n".join("  " + json.dumps([*k, *v]) for k, v in sorted(s.items()))
    (HERE / "reading.json").write_text(f'{{"tokens": {json.dumps(tokens)},\n "columns": ["family", "format", "model", "right", "asked", '
                                       f'"other_column", "other_row"],\n "scores": [\n{rows}]}}\n', encoding="utf-8")
    for fam in FAMILIES:
        print(f"\n{fam:10}", *(f"{m[:13]:>14}" for m in models), f"{'TOUS':>14}   autre colonne / autre ligne")
        for f in FORMATS:
            c = [s.get((fam, f, m), [0, 0, 0, 0]) for m in models]
            t = [sum(x[i] for x in c) for i in range(4)]
            if t[1]:
                print(f"{f:12}", *(f"{100 * x[0] / x[1]:>12.0f} %" if x[1] else f"{'-':>14}" for x in c),
                      f"{100 * t[0] / t[1]:>6.0f} % ({t[1]})  {t[2]:>6} / {t[3]}")


if __name__ == "__main__":
    main()
