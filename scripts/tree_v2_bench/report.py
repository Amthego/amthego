"""Ecrit docs/BENCHMARK_ARBRE_V2.md depuis les fichiers JSON de ce dossier. Aucun chiffre a la main.

    python3 scripts/tree_v2_bench/report.py          # --check : la page est-elle a jour ?"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE.parents[1] / "docs" / "BENCHMARK_ARBRE_V2.md"
NAMES = {"json": "JSON compact", "json_indent": "JSON indenté", "toon": "TOON", "tron": "TRON", "zon": "ZON", "gcf": "GCF",
         "tauq": "Tauq", "pakt": "PAKT", "ploon": "PLOON", "yaml": "YAML", "xml": "XML", "csv": "CSV", "msgpack": "MessagePack", "cbor": "CBOR", "v1": "Amthe v1",
         "names": "**v2 `names`**", "columns": "**v2 `columns`**", "max": "**v2 `max`**", "columns_long": "v2 `columns`, consigne longue",
         "columns_sans": "v2 `columns`, sans consigne"}
TOKENIZERS = {"o200k": "OpenAI o200k", "claude_old": "Claude (ancien, public)", "gemini": "Gemini", "llama3": "Llama 3",
              "qwen3": "Qwen 3", "deepseek_v3": "DeepSeek V3", "mistral_nemo": "Mistral Nemo"}
MODELS = {"gemma4-e2b": "Gemma 4 E2B", "granite4-3b": "Granite 4 3B", "ministral3-3b": "Ministral 3 3B", "qwen3.5-4b": "Qwen 3.5 4B",
          "llama3.2-3b": "Llama 3.2 3B"}
FAMILIES = {"W": "douze colonnes simples", "G": "objets imbriqués", "D": "valeurs presque toujours pareilles",
            "T": "adresses faites d'autres champs"}
V2, OURS = ("names", "columns", "max"), ("v1", "names", "columns", "max")
BINARY = ("msgpack", "cbor")
BIG = "gpt-oss-20b"                                        # reflechit avant de repondre : compte a part


def fr(x, digits=1):
    return f"{x:.{digits}f}".replace(".", ",").replace("-", "−")


def share(x, interval=False):
    """« 72 % ± 5 » : part de bonnes reponses, avec l'intervalle a 95 % d'une proportion. x : [justes, posees, ...]."""
    if not x or not x[1]:
        return "—"
    p = x[0] / x[1]
    return f"{fr(100 * p, 0)} %" + (f" ± {fr(196 * (p * (1 - p) / x[1]) ** .5, 0)}" if interval else "")


def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def load(name):
    return json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))


def part(sizes, f, k=0, guided=False):
    """Moyenne par document, en % du JSON compact du meme document."""
    x = [100 * (s[f][k] + (s[f + " consigne"][k] if guided else 0)) / s["json"][k] for s in sizes.values() if f in s]
    return sum(x) / len(x)


def in_tokens(f):
    """Nom d'un format la ou on compte des tokens : un modele ne lit un format binaire qu'ecrit en texte."""
    return NAMES[f] + (", en base64" if f in BINARY else "")


def exact(d, f):
    """Documents relus a l'identique. Le lecteur de GCF et celui de Tauq rendent d'autres types, que la comparaison refuse."""
    return "non vérifié" if f in ("gcf", "tauq") else f"{d['exact'][f]}/{sum(f in s for s in d['sizes'].values())}"


def tokens_table(d, formats):
    """Un format par ligne, du plus court au plus long."""
    formats = sorted(formats, key=lambda f: part(d["sizes"], f))
    return table(["Format", *(TOKENIZERS[t] for t in d["tokenizers"]), "Relus à l'identique"],
                 [[in_tokens(f), *(fr(part(d["sizes"], f, k)) for k in range(len(d["tokenizers"]))), exact(d, f)] for f in formats])


def nested(f, model=None, kind=None):
    """[justes, posees] sur les donnees imbriquees (relations.py). Sans modele : les petits, ensemble."""
    got = [x for k, by in load("relations").items() if kind in (None, k) for m, x in by.get(f, {}).items()
           if m == model or model is None and m != BIG]
    return [sum(x) for x in zip(*got)]


def page():
    held, design, read = load("sizes_held_out"), load("sizes_design"), load("reading")
    hs, ds, n, m = held["sizes"], design["sizes"], len(held["sizes"]), len(design["sizes"])
    formats = [f for f in held["exact"] if f not in ("json", "csv")]
    safe = [f for f in formats if f not in OURS and held["exact"][f] == n and design["exact"][f] == m]
    ho, do = held["octets"], design["octets"]
    flat = {k: x for k, x in {**ds, **hs}.items() if "csv" in x}
    beaten = {f: [k for k, s in ho.items() if s[f][0] <= s["columns"][0]] for f in BINARY}
    place = load("common_value")
    best = min(safe, key=lambda f: part(hs, f))
    score = {}
    for family, f, model, right, asked, col, row in read["scores"]:
        for key in ((family, f, model), (family, f, ""), ("", f, model), ("", f, "")):
            score[key] = [a + b for a, b in zip(score.get(key, [0, 0, 0, 0]), (right, asked, col, row))]
    models = [x for x in MODELS if ("", "json", x) in score]
    read_formats = [f for f in NAMES if ("", f, "") in score]

    def rate(key, interval=False):
        return share(score.get(key), interval)

    def cost(f, family=None):
        x = [v for k, by in read["tokens"].items() if family in (None, k) for v in by[f]]
        return round(sum(x) / len(x))
    first = sum(s["columns"][0] <= min(s[f][0] for f in ("json", "v1", *safe)) for s in hs.values())
    small = [k for k, s in hs.items() if s["columns"][0] + s["columns consigne"][0] >= s["json"][0]]
    win = sorted(hs, key=lambda k: hs[k]["columns"][0] / hs[k]["json"][0])
    asked = score["", "json", ""][1]
    out = [f"""# Arbre Amthe v2 : mesures (2027-01-02)

Page écrite par `scripts/tree_v2_bench/report.py` à partir des résultats bruts du même dossier : aucun chiffre n'est
tapé à la main. Le format : [AMTHE_ARBRE_V2_SPEC.md](AMTHE_ARBRE_V2_SPEC.md).

## En bref

{n} vrais documents gardés de côté pendant la conception : la façon d'écrire n'a pas été retouchée après les avoir mesurés.
Moyenne par document, en tokens OpenAI (o200k) ; plus petit = mieux. La consigne, elle, a été raccourcie ensuite, d'après
le banc de lecture.

{table(["Format", "% du JSON compact", "Consigne comprise", "Relus à l'identique"],
       [[in_tokens(f), fr(part(hs, f)), fr(part(hs, f, guided=True)) if f + " consigne" in next(iter(hs.values())) else "—",
         exact(held, f)] for f in sorted(["json", *formats], key=lambda f: part(hs, f))])}

- **Tokens : c'est le plus court des formats sans perte mesurés ici.** `columns` prend {fr(100 - part(hs, 'columns'), 0)} % de tokens de moins que le JSON
  compact, `max` {fr(100 - part(hs, 'max'), 0)} %, la v1 {fr(100 - part(hs, 'v1'), 0)} %. Le meilleur autre format relu à l'identique partout, {NAMES[best]} : {fr(100 - part(hs, best), 0)} %.
  PLOON est plus court, mais il perd des champs.
- **Octets : plus petit aussi que les formats binaires.** `columns` prend {fr(part(ho, 'columns'), 0)} % des octets du JSON compact, MessagePack {fr(part(ho, 'msgpack'), 0)} %,
  CBOR {fr(part(ho, 'cbor'), 0)} % ; compressés par gzip : {fr(part(ho, 'columns', 1), 0)} %, {fr(part(ho, 'msgpack', 1), 0)} % et {fr(part(ho, 'cbor', 1), 0)} %.
- **Lecture : `names` se lit presque comme le JSON, `columns` comme TOON, `max` nettement moins bien.** Les mêmes
  {asked // len(models)} questions à {len(models)} modèles locaux de 2 à 4 milliards de paramètres, soit {asked} réponses par format :
  JSON {rate(('', 'json', ''), True)} de bonnes réponses, `names` {rate(('', 'names', ''), True)}, TOON {rate(('', 'toon', ''), True)}, v1 {rate(('', 'v1', ''), True)}, `columns` {rate(('', 'columns', ''), True)},
  `max` {rate(('', 'max', ''), True)}.
- **Aucun grand modèle n'a été testé.** Ce banc compare des façons d'écrire ; il ne dit pas ce qu'un grand modèle en lit.
- **Consigne** : de {min(s['columns consigne'][0] for s in hs.values())} à {max(s['columns consigne'][0] for s in hs.values())} tokens, selon les règles employées. Avec elle, le gain moyen de `columns` tombe à {fr(100 - part(hs, 'columns', guided=True), 0)} %,
  et {f"{len(small)} documents sur {n} ({', '.join(f'`{k}`' for k in small)}) deviennent plus longs" if small else 'aucun document ne devient plus long'} que le JSON.
  Une première consigne expliquait aussi ce qui se devine (colonnes, `nom=valeur`) : `columns` était lu à {rate(('', 'columns_long', ''), True)},
  contre {rate(('', 'columns', ''), True)} avec la consigne courte et {rate(('', 'columns_sans', ''), True)} sans consigne.

## Tokens

Moyenne par document, en % des tokens du JSON compact du même document.

### {n} documents gardés de côté

{tokens_table(held, formats)}

### {m} documents qui ont servi à concevoir le format

{tokens_table(design, formats)}

Le gain est plus grand ici : le format a été réglé sur ces documents. Le chiffre à retenir est celui des documents gardés
de côté. Huit d'entre eux (`crates_*`, `npm_axios`, `npm_express`, `npm_lodash`, `pypi_django`, `pypi_requests`,
`wd_adams`) servent aussi au banc du proxy MCP, dont le total en caractères a été vu pendant la conception.

### Ce que perdent les autres formats

Chaque format est écrit puis relu par sa propre bibliothèque (versions dans `package.json`). « Relus à l'identique »
compte les documents qui reviennent exactement pareils. Un format qui perd des données peut être plus court pour cette
seule raison.

- **PLOON** perd des champs : `{{"t":"hello","n":3,"l":[1,2]}}` devient `[l#2]();1:1|1;1:2|2`, sans `t` ni `n`.
- **XML** ne garde pas les types : un nombre ou un texte, une liste d'un seul élément ou un objet.
- **GCF et Tauq** : leurs lecteurs rendent des objets d'un autre type (`Map`, `BigInt`), que notre comparaison, stricte,
  refuse. Leur aller-retour n'est donc ni confirmé ni infirmé ici.
- **TONL** n'est pas mesuré : son paquet ne se charge pas tel quel.
- **CSV** n'écrit qu'un tableau simple, soit {len(flat)} documents sur {n + m}. Sur ceux-là : CSV {fr(part(flat, 'csv'))} % du JSON compact, `columns`
  {fr(part(flat, 'columns'))} %, `max` {fr(part(flat, 'max'))} %, TOON {fr(part(flat, 'toon'))} %. CSV perd le nom qui entoure le tableau et confond un texte vide et une valeur absente.

### Document par document (tokens o200k, documents gardés de côté)

{table(["Document", "JSON compact", "TOON", NAMES[best], "CSV", "v1", *(NAMES[f] for f in V2), "consigne `columns`"],
       [[f"`{k}`", *(s[f][0] if f in s else "—" for f in ("json", "toon", best, "csv", "v1", *V2)), s["columns consigne"][0]] for k, s in hs.items()])}

`columns` est le plus court des formats relus à l'identique partout sur {first} documents sur {n} ; CSV fait mieux que lui sur
{sum(s['csv'][0] < s['columns'][0] for s in flat.values())} des {len(flat)} tableaux simples des deux jeux. Les plus gros gains de `columns` : {", ".join(f"`{k}` ({fr(100 * hs[k]['columns'][0] / hs[k]['json'][0] - 100, 0)} %)" for k in win[:4])}. Les plus petits :
{", ".join(f"`{k}` ({fr(100 * hs[k]['columns'][0] / hs[k]['json'][0] - 100, 0)} %)" for k in win[:-5:-1])} : du texte libre et des listes de nombres, où
il n'y a presque rien à mettre en commun.

## Octets

La place sur le disque ou sur le réseau, en % du JSON compact du même document, sans consigne. MessagePack et CBOR comptent ici
pour leurs vrais octets, pas pour leur base64 ; CBOR est écrit sous sa forme la plus courte.

{table(["Format", "Gardés de côté", "après gzip", "De conception", "après gzip"],
       [[NAMES[f], *(fr(part(x, f, k)) for x in (ho, do) for k in (0, 1))] for f in sorted(["json", *formats], key=lambda f: part(ho, f))])}

- `columns` écrit chaque nom de champ une fois ; MessagePack et CBOR le répètent à chaque ligne, comme le JSON.
- MessagePack est plus petit que `columns` sur {len(beaten['msgpack'])} documents gardés de côté sur {n} ({", ".join(f"`{k}`" for k in beaten['msgpack'])}), CBOR sur
  {len(beaten['cbor'])} : des listes de nombres, des objets tous différents ou du texte libre.
- **Après gzip, l'écart est petit.** gzip trouve déjà les répétitions : pour de l'archivage, `columns` ne fait gagner que
  {fr(100 - part(ho, 'columns', 1), 0)} % de plus que le JSON. Son intérêt est ce qu'un modèle lit, et il ne lit pas du gzip.

## Lecture

{len(models)} petits modèles locaux, sans hasard (température 0), {asked // len(models) // 12} tables de données fictives, douze questions par table : dix
« quelle est la valeur de ce champ », deux « quelle ligne a cette valeur ». Mêmes données et mêmes questions pour chaque
modèle et chaque format, précédées de la consigne réelle du format. Une réponse est juste si elle est exactement la valeur.

{table(["Format", "Tokens par texte", *(MODELS[x] for x in models), "Tous"],
       [[NAMES[f], cost(f), *(rate(("", f, x)) for x in models), rate(("", f, ""), True)] for f in read_formats])}

Par genre de table, tous modèles ensemble (entre parenthèses : tokens par texte, consigne comprise) :

{table(["Format", *(FAMILIES.values())],
       [[NAMES[f], *(f"{rate((k, f, ''))} ({cost(f, k)})" for k in FAMILIES)] for f in read_formats])}

L'intervalle (±) est celui à 95 % d'une proportion ; deux formats dont l'écart est plus petit ne sont pas départagés.

Parmi les erreurs, la réponse était la valeur d'une autre colonne de la ligne, ou d'une autre ligne de la colonne :

{table(["Format", "Erreurs", "autre colonne", "autre ligne"],
       [[NAMES[f], s[1] - s[0], s[2], s[3]] for f in read_formats for s in [score["", f, ""]]])}

### Où écrire une valeur que toutes les lignes ont ?

Le même champ demandé pour chacune des douze lignes de trois tables (`common_value.py`) :

{table(["Le champ", *(MODELS[x] for x in models), "Tous"],
       [[v, *(f"{by[x][0]}/{by[x][1]}" if x in by else "—" for x in models), f"{sum(a for a, _ in by.values())}/{sum(b for _, b in by.values())}"]
        for v, by in place.items()])}

D'où trois choix du format : une valeur commune est **devant** les colonnes ; elle est vraie pour **toutes** les lignes ; et
le niveau `names`, fait pour ces petits modèles, n'en écrit pas du tout.

## Ce que ces mesures ne disent pas

- Aucun grand modèle (GPT, Claude, Gemini) n'a été interrogé.
- Le tokenizer « Claude (ancien, public) » n'est pas celui des modèles Claude actuels, qui n'est pas publié.
- Les questions de lecture sont simples : pas de calcul, pas de synthèse, des tables de 8 à 12 lignes.
- Le format est fait pour des données **écrites par un programme et lues par un modèle**. Faire écrire la v2 à un modèle
  n'a pas été mesuré : pour ça, voir la v1 et Amthe strict ([BENCHMARK_AMTHE.md](BENCHMARK_AMTHE.md)).
- D'autres formats existent. Ceux-ci sont ceux qui avaient, le jour de la mesure, un paquet npm qui écrit et relit du JSON
  quelconque, et les formats courants (CSV, XML, YAML).

## Refaire ces mesures

```bash
npm install --prefix scripts/tree_v2_bench
python3 scripts/tree_v2_bench/sizes.py design
python3 scripts/tree_v2_bench/sizes.py held_out
python3 scripts/tree_v2_bench/reading.py make      # puis ask.mjs, un modèle à la fois
python3 scripts/tree_v2_bench/reading.py score
python3 scripts/tree_v2_bench/common_value.py make # pareil, puis : common_value.py score
python3 scripts/tree_v2_bench/report.py
```

Les sources publiques et leurs empreintes sont dans `corpus.py`, les réponses brutes des modèles dans
`reading_<modèle>.jsonl` et `common_value_<modèle>.jsonl`."""]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    text = page()
    if "--check" in sys.argv:
        sys.exit(PAGE.read_text(encoding="utf-8") != text)
    PAGE.write_text(text, encoding="utf-8")
    print(PAGE)
