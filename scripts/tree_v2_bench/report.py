"""Ecrit docs/BENCHMARK_ARBRE_V2.md depuis sizes_design.json, sizes_held_out.json et reading.json. Aucun chiffre a la main.

    python3 scripts/tree_v2_bench/report.py          # --check : la page est-elle a jour ?"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE.parents[1] / "docs" / "BENCHMARK_ARBRE_V2.md"
NAMES = {"json": "JSON compact", "toon": "TOON", "tron": "TRON", "zon": "ZON", "gcf": "GCF", "tauq": "Tauq", "pakt": "PAKT",
         "ploon": "PLOON", "yaml": "YAML", "v1": "Amthe v1", "names": "v2 `names`", "columns": "v2 `columns`", "max": "v2 `max`"}
TOKENIZERS = {"o200k": "OpenAI o200k", "claude_old": "Claude (ancien, public)", "gemini": "Gemini", "llama3": "Llama 3",
              "qwen3": "Qwen 3", "deepseek_v3": "DeepSeek V3", "mistral_nemo": "Mistral Nemo"}
MODELS = {"gemma4-e2b": "Gemma 4 E2B", "granite4-3b": "Granite 4 3B", "ministral3-3b": "Ministral 3 3B", "qwen3.5-4b": "Qwen 3.5 4B",
          "llama3.2-3b": "Llama 3.2 3B"}
FAMILIES = {"W": "douze colonnes simples", "G": "objets imbriqués", "D": "valeurs presque toujours pareilles",
            "T": "adresses faites d'autres champs"}
V2, OURS = ("names", "columns", "max"), ("v1", "names", "columns", "max")


def fr(x, digits=1):
    return f"{x:.{digits}f}".replace(".", ",").replace("-", "−")


def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def load(name):
    return json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))


def part(sizes, f, k=0, guided=False):
    """Moyenne par document, en % du JSON compact du meme document."""
    x = [100 * (s[f][k] + (s[f + " consigne"][k] if guided else 0)) / s["json"][k] for s in sizes.values() if f in s]
    return sum(x) / len(x)


def total(sizes, f, guided=False):
    """Tous les documents ensemble, en % du JSON compact."""
    return 100 * sum(s[f][0] + (s[f + " consigne"][0] if guided else 0) for s in sizes.values() if f in s) / sum(s["json"][0] for s in sizes.values() if f in s)


def tokens_table(d, formats):
    rows = [[TOKENIZERS[t], *(fr(part(d["sizes"], f, k)) for f in formats)] for k, t in enumerate(d["tokenizers"])]
    n = len(d["sizes"])
    return table(["Tokenizer", *(NAMES[f] for f in formats)], rows + [["Relus à l'identique", *(f"{d['exact'][f]}/{n}" for f in formats)]])


def page():
    held, design, read = load("sizes_held_out"), load("sizes_design"), load("reading")
    hs, ds, n, m = held["sizes"], design["sizes"], len(held["sizes"]), len(design["sizes"])
    formats = [f for f in held["exact"] if f != "json"]
    safe = [f for f in formats if f not in OURS and held["exact"][f] == n and design["exact"][f] == m]
    best = min(safe, key=lambda f: part(hs, f))
    score = {}
    for family, f, model, right, asked, col, row in read["scores"]:
        for key in ((family, f, model), (family, f, ""), ("", f, model), ("", f, "")):
            score[key] = [a + b for a, b in zip(score.get(key, [0, 0, 0, 0]), (right, asked, col, row))]
    models = [x for x in MODELS if ("", "json", x) in score]
    read_formats = [f for f in NAMES if ("", f, "") in score]

    def rate(key, interval=False):
        if key not in score:
            return "—"
        right, asked = score[key][:2]
        p = right / asked
        return f"{fr(100 * p, 0)} %" + (f" ± {fr(196 * (p * (1 - p) / asked) ** .5, 0)}" if interval else "")

    def cost(f, family=None):
        x = [v for k, by in read["tokens"].items() if family in (None, k) for v in by[f]]
        return round(sum(x) / len(x))
    small = [k for k, s in hs.items() if s["columns"][0] + s["columns consigne"][0] >= s["json"][0]]
    win = sorted(hs, key=lambda k: hs[k]["columns"][0] / hs[k]["json"][0])
    asked = score["", "json", ""][1]
    out = [f"""# Arbre Amthe v2 : mesures (2027-01-02)

Page écrite par `scripts/tree_v2_bench/report.py` à partir des résultats bruts du même dossier : aucun chiffre n'est
tapé à la main. Le format : [AMTHE_ARBRE_V2_SPEC.md](AMTHE_ARBRE_V2_SPEC.md).

## En bref

Sur {n} documents réels jamais regardés pendant la conception, en tokens OpenAI (o200k), moyenne par document :

{table(["Format", "% du JSON compact", "Consigne comprise", "Relus à l'identique"],
       [[NAMES[f], fr(part(hs, f)), fr(part(hs, f, guided=True)) if f + " consigne" in next(iter(hs.values())) else "—",
         f"{held['exact'][f]}/{n}"] for f in sorted(formats, key=lambda f: part(hs, f))])}

- **L'arbre v2 prend {fr(100 - part(hs, 'columns'), 0)} % de tokens de moins que le JSON compact**, et {fr(100 - part(hs, 'max'), 0)} % au
  niveau `max`. La v1 : {fr(100 - part(hs, 'v1'), 0)} %. Le meilleur autre format relu sans perte partout, {NAMES[best]} : {fr(100 - part(hs, best), 0)} %.
- **Le modèle doit aussi lire la consigne**, {min(s['columns consigne'][0] for s in hs.values())} à {max(s['columns consigne'][0] for s in hs.values())} tokens selon les règles employées. Avec elle, le gain
  moyen est de {fr(100 - part(hs, 'columns', guided=True), 0)} %. Sur un petit document elle peut manger tout le gain : c'est le cas de {len(small)} documents
  sur {n}{' (' + ', '.join(f'`{k}`' for k in small) + ')' if small else ''}. Donnée une seule fois pour plusieurs documents, elle ne compte plus.
- **Lecture par {len(models)} petits modèles locaux** ({asked} questions par format) : JSON {rate(('', 'json', ''), True)} de bonnes réponses, v2
  `names` {rate(('', 'names', ''), True)}, `columns` {rate(('', 'columns', ''), True)}, `max` {rate(('', 'max', ''), True)}, TOON {rate(('', 'toon', ''), True)}, v1 {rate(('', 'v1', ''), True)}.
- **Aucun grand modèle n'a été testé** : ce banc dit ce que de petits modèles savent lire, pas ce que les grands en feraient.

## Tokens

Moyenne par document, en % des tokens du JSON compact du même document (plus petit = mieux).

### {n} documents gardés de côté

{tokens_table(held, formats)}

### {m} documents qui ont servi à concevoir le format

{tokens_table(design, formats)}

Chaque format est écrit puis relu par sa propre bibliothèque (versions dans `package.json`). « Relus à l'identique »
compte les documents qui reviennent exactement pareils ; un format qui perd des données peut être plus court pour cette
seule raison.
- **PLOON** perd des champs : `{{"t":"hello","n":3,"l":[1,2]}}` devient `[l#2]();1:1|1;1:2|2`, sans `t` ni `n`.
- **GCF et Tauq** : leurs lecteurs rendent des objets d'un autre type (`Map`, `BigInt`) que notre comparaison, stricte,
  refuse. Leur aller-retour est donc **non vérifié ici**, ni confirmé ni infirmé.
- **TONL** n'est pas mesuré : son paquet ne se charge pas tel quel.

### Document par document (tokens o200k, documents gardés de côté)

{table(["Document", "JSON compact", "TOON", NAMES[best], "v1", *(NAMES[f] for f in V2), "consigne `columns`"],
       [[f"`{k}`", *(s[f][0] if f in s else "—" for f in ("json", "toon", best, "v1", *V2)), s["columns consigne"][0]] for k, s in hs.items()])}

Les plus gros gains du niveau `columns` : {", ".join(f"`{k}` ({fr(100 * hs[k]['columns'][0] / hs[k]['json'][0] - 100, 0)} %)" for k in win[:4])} ; les plus petits :
{", ".join(f"`{k}` ({fr(100 * hs[k]['columns'][0] / hs[k]['json'][0] - 100, 0)} %)" for k in win[:-4:-1])}. Tous documents ensemble, `columns` fait
{fr(total(hs, 'columns'))} % des tokens du JSON compact ({fr(total(hs, 'columns', True))} % avec une consigne par document), et `max`
{fr(total(hs, 'max'))} % ({fr(total(hs, 'max', True))} %).

## Lecture

{len(models)} petits modèles locaux, sans hasard (température 0), douze tables de données fictives, douze questions par table : dix
« quelle est la valeur de ce champ », deux « quelle ligne a cette valeur ». Mêmes données et mêmes questions pour chaque
format, précédées de la consigne réelle du format. Une réponse est juste si elle est exactement la valeur.

{table(["Format", "Tokens par texte", *(MODELS[x] for x in models), "Tous"],
       [[NAMES[f], cost(f), *(rate(("", f, x)) for x in models), rate(("", f, ""), True)] for f in read_formats])}

Par genre de table, tous modèles ensemble (entre parenthèses : tokens par texte, consigne comprise) :

{table(["Format", *(FAMILIES.values())],
       [[NAMES[f], *(f"{rate((k, f, ''))} ({cost(f, k)})" for k in FAMILIES)] for f in read_formats])}

L'intervalle (±) est celui à 95 % d'une proportion ; deux formats dont l'écart est plus petit ne sont pas départagés.

Parmi les erreurs, la réponse était la valeur d'une autre colonne de la ligne, ou d'une autre ligne de la colonne :

{table(["Format", "Erreurs", "autre colonne", "autre ligne"],
       [[NAMES[f], s[1] - s[0], s[2], s[3]] for f in read_formats for s in [score["", f, ""]]])}

## Ce que ces mesures ne disent pas

- Aucun grand modèle (GPT, Claude, Gemini) n'a été interrogé.
- Le tokenizer « Claude (ancien, public) » n'est pas celui des modèles Claude actuels, qui n'est pas publié.
- Les questions de lecture sont simples : pas de calcul, pas de synthèse, des tables de 8 à 12 lignes.
- Le format est fait pour des données **écrites par un programme et lues par un modèle**. Faire écrire la v2 à un modèle
  n'a pas été mesuré : pour ça, voir la v1 et Amthe strict ([BENCHMARK_AMTHE.md](BENCHMARK_AMTHE.md)).

## Refaire ces mesures

```bash
npm install --prefix scripts/tree_v2_bench
python3 scripts/tree_v2_bench/sizes.py design
python3 scripts/tree_v2_bench/sizes.py held_out
python3 scripts/tree_v2_bench/reading.py make      # puis ask.mjs, un modèle à la fois
python3 scripts/tree_v2_bench/reading.py score
python3 scripts/tree_v2_bench/report.py
```

Les sources publiques et leurs empreintes sont dans `corpus.py`, les réponses brutes des modèles dans
`reading_<modèle>.jsonl`."""]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    text = page()
    if "--check" in sys.argv:
        sys.exit(PAGE.read_text(encoding="utf-8") != text)
    PAGE.write_text(text, encoding="utf-8")
    print(PAGE)
