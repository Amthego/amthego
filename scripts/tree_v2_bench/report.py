"""Ecrit docs/BENCHMARK_ARBRE_V2.md depuis les fichiers JSON de ce dossier. Aucun chiffre a la main.

    python3 scripts/tree_v2_bench/report.py          # --check : la page est-elle a jour ?"""
import json
import sys
from pathlib import Path

import ia
import relations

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
LARGE = {"gemini": "Gemini (version non notée)", "gpt": "GPT 6.2"}   # comme l'application les affichait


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


def large():
    """{(test dur ?, modele): {ecriture: [justes, notees, perdues, notes]}} : reponses de grands modeles, copiees a la main."""
    out = {}
    for path in sorted((ia.DIR / "reponses").glob("*.txt")):
        who, form = path.stem.split("_", 1)
        hard, form = form.startswith("dur_"), form.removeprefix("dur_")
        notes = ia.noter(path.read_text(encoding="utf-8"), ia.le_test(hard)[1])
        ok = [x for *_, x in notes]
        out.setdefault((hard, LARGE[who]), {})[form] = [ok.count(True), len(ok) - ok.count(None), ok.count(None), notes]
    return dict(sorted(out.items()))


def sentences():
    """{format: reponses comptees fausses qui sont une phrase, pas une valeur}, sur les donnees imbriquees."""
    out, docs = {}, relations.data()
    for path in HERE.glob("relations_*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            k, formats = r["id"].rsplit("|", 1)
            n = sum(len(a.split()) > 4 and not relations.good(a, kind, want) for a, (kind, _, want) in zip(r["a"], docs[k][1]))
            for f in formats.split(","):
                out[f] = out.get(f, 0) + n
    return out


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
    order = sorted((f for f in read_formats if not f.startswith("columns_")), key=lambda f: -score["", f, ""][0])
    kinds, deep = load("relations"), sorted(("json", "toon", "names", "columns"), key=lambda f: -nested(f)[0])
    deep_big = [f for f in deep if nested(f, BIG)]
    control, said, hands = load("control"), sentences(), large()
    marks = lambda x: f"{x[0]}/{x[1]}" + (f" ({x[2]} adresses perdues à la copie)" if x[2] else "") if x else "—"
    sums = {form: [sum(x[form][k] for x in hands.values() if form in x) for k in range(3)] for form in ("columns", "json")}
    wrong = [[who, a[1], a[2], a[3], b[3]] for (_, who), x in hands.items() if len(x) == 2
             for a, b in zip(x["columns"][3], x["json"][3]) if False in (a[4], b[4])]
    twin = hands[True, LARGE["gpt"]]
    assert len(wrong) == 3 and twin["columns"][3] == twin["json"][3], "le paragraphe sur les erreurs de GPT est a revoir"
    hurt = load("damage")
    relu = [sum(x) for x in zip(*control["relu"].values())]
    lost = lambda what, f: share([hurt[what][f][1], sum(hurt[what][f])])
    out = [f"""# Arbre Amthe v2 : mesures (2027-01-02)

Page écrite par `scripts/tree_v2_bench/report.py` à partir des résultats bruts du même dossier : aucun chiffre n'est
tapé à la main. Le format : [AMTHE_ARBRE_V2_SPEC.md](AMTHE_ARBRE_V2_SPEC.md).

## En bref

{n} vrais documents gardés de côté pendant la conception. `columns` et `max` n'ont pas été retouchés après les avoir mesurés ;
la consigne et le niveau `names` l'ont été ensuite, d'après les questions de lecture seulement. Moyenne par document, en tokens
OpenAI (o200k) ; plus petit = mieux.

{table(["Format", "% du JSON compact", "Consigne comprise", "Relus à l'identique"],
       [[in_tokens(f), fr(part(hs, f)), fr(part(hs, f, guided=True)) if f + " consigne" in next(iter(hs.values())) else "—",
         exact(held, f)] for f in sorted(["json", *formats], key=lambda f: part(hs, f))])}

- **Tokens : c'est le plus court des formats sans perte mesurés ici.** `columns` prend {fr(100 - part(hs, 'columns'), 0)} % de tokens de moins que le JSON
  compact, `max` {fr(100 - part(hs, 'max'), 0)} %, la v1 {fr(100 - part(hs, 'v1'), 0)} %. Le meilleur autre format relu à l'identique partout, {NAMES[best]} : {fr(100 - part(hs, best), 0)} %.
  PLOON est plus court, mais il perd des champs.
- **Octets : plus petit aussi que les formats binaires.** `columns` prend {fr(part(ho, 'columns'), 0)} % des octets du JSON compact, MessagePack {fr(part(ho, 'msgpack'), 0)} %,
  CBOR {fr(part(ho, 'cbor'), 0)} % ; compressés par gzip : {fr(part(ho, 'columns', 1), 0)} %, {fr(part(ho, 'msgpack', 1), 0)} % et {fr(part(ho, 'cbor', 1), 0)} %.
- **Lecture, grands modèles : {" et ".join(dict.fromkeys(who.split(" (")[0] for _, who in hands))} lisent `columns` {"sans faute" if sums["columns"][0] == sums["columns"][1] else "presque sans faute"}**, {sums["columns"][0]} réponses justes sur {sums["columns"][1]}
  (JSON : {sums["json"][0]} sur {sums["json"][1]}). Un [test à coller](../conformance/tree_v2/ia/README.md), fait à la main ; Claude et Mistral restent à faire.
- **Lecture, petits modèles : moins bien que le JSON.** Tables simples, les mêmes {asked // len(models)} questions à {len(models)} modèles locaux de 2 à 4 milliards de paramètres, soit {asked} réponses
  par format : {", ".join(f"{NAMES[f].strip('*')} {rate(('', f, ''), True)}" for f in order)}.
  Données imbriquées (commandes et leurs lignes, projets, tâches et étapes, champs absents ou nuls) : {", ".join(f"{NAMES[f].strip('*')} {share(nested(f), True)}" for f in deep)}.
  Pour eux : le JSON, ou `names`.
- **Lecture, modèle local plus gros**, gpt-oss 20B (20 milliards de paramètres), sur les mêmes données imbriquées : {", ".join(f"{NAMES[f].strip('*')} {nested(f, BIG)[0]}/{nested(f, BIG)[1]}" for f in deep_big)}.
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

### Grands modèles

Un test collé à la main dans une conversation, sans outil, et noté par `ia.py` :
[textes, questions et réponses reçues](../conformance/tree_v2/ia/README.md). Questions : valeurs, adresses à composer, lignes filles,
parents, comptes, sommes, et `null`, absent ou inconnu.

{table(["Modèle", "Test", "v2 `columns`", "JSON compact"],
       [[who, "60 questions, plus dures" if hard else "40 questions", marks(x.get("columns")), marks(x.get("json"))] for (hard, who), x in hands.items()])}

Les erreurs :

{table(["Modèle", "Question", "Attendu", "Répondu, v2 `columns`", "Répondu, JSON"], wrong)}

- B-19 est le rayon du produit de la ligne suivante, dans la même commande : la bonne colonne, une ligne trop bas. Il manque 11 à la
  somme, la quantité d'une seule ligne.
- GPT a donné **les mêmes 60 réponses dans les deux formats**, erreurs comprises : rien ne montre que le format en soit la cause. Mais
  si la deuxième conversation se souvenait de la première, ce contrôle ne vaut rien : à refaire en conversation temporaire.

Un sans-faute à 40 questions permet d'affirmer au moins {fr(100 * .025 ** (1 / 40), 0)} % de bonnes réponses
(intervalle à 95 %), à 100 questions au moins {fr(100 * .025 ** (1 / 100), 0)} %.

### Petits modèles

**Ces chiffres ont été refaits le 2 janvier 2027.** Le banc avait un défaut : d'un texte au suivant, la bibliothèque gardait les
morceaux communs du texte d'avant, décalés, et deux textes presque pareils pouvaient se mélanger. Les questions ont été reposées.
Réponses identiques à celles d'avant : {", ".join(f"{MODELS[m]} {a} sur {b}" for m, (a, b) in control["ancien_banc"].items())}. Sur les
tables simples, la moyenne d'un format a bougé d'au plus {fr(control["ecart"])} point. Pour Qwen, lent et {"jamais" if control["ancien_banc"]["qwen3.5-4b"][0] == control["ancien_banc"]["qwen3.5-4b"][1] else "presque jamais"} touché, ces
{control["ancien_banc"]["qwen3.5-4b"][1]} questions ont suffi ; ses autres réponses d'avant sont gardées. Contrôle du banc corrigé, sur {relu[3]} questions : tout relire depuis
le début à chaque fois donne la même réponse {relu[0]} fois et {relu[2]} réponses justes, contre {relu[1]} pour le banc. Ce n'est pas le
banc, ce sont les arrondis : deux relectures complètes, qui ne diffèrent que par la taille des calculs, donnent la même réponse
{sum(x[0] for x in control["arrondi"].values())} fois sur {sum(x[1] for x in control["arrondi"].values())}. Un petit modèle hésite souvent entre deux réponses : ne lisez rien dans un écart de quelques points.

#### Tables simples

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

#### Données imbriquées

`relations.py` : des commandes et leurs lignes, des projets avec leurs tâches et leurs étapes, et des fiches où un champ est
parfois absent, parfois nul. Questions par format : {", ".join(f"{MODELS[x]} {nested('json', x)[1]}" for x in models)}.
Une phrase au lieu de la valeur demandée compte comme fausse, même si la valeur s'y trouve : {", ".join(f"{n} dans {NAMES[f].strip('*')}" for f, n in sorted(said.items(), key=lambda x: -x[1]) if n)}.

{table(["Format", *(MODELS[x] for x in models), "Tous"],
       [[NAMES[f], *(share(nested(f, x)) for x in models), share(nested(f), True)] for f in deep])}

Par genre de question, tous modèles ensemble :

{table(["Question", *(NAMES[f] for f in deep)], [[what, *(share(nested(f, None, k)) for f in deep)] for k, what in relations.KINDS.items() if k in kinds])}

- **Un petit modèle lit nettement moins bien `columns` ici.** Les colonnes d'une liste fille y sont annoncées une seule fois,
  tout en haut : il perd la colonne et le parent. TOON redit les colonnes et le nombre de lignes à chaque liste ; `names` écrit
  la liste sur la ligne de son parent, avec chaque nom, comme le JSON.
- Aucun format n'aide vraiment à additionner : ces modèles calculent mal. Faites calculer le programme.

#### Un modèle plus gros

gpt-oss 20B (20 milliards de paramètres) réfléchit brièvement avant de répondre. Sur deux de ces documents :
{", ".join(f"{a}/{b} en {NAMES[f].strip('*')}" for f in deep_big for a, b in [nested(f, BIG)])}. L'écart des petits modèles a presque disparu.

#### Où écrire une valeur que toutes les lignes ont ?

Le même champ demandé pour chacune des douze lignes de trois tables (`common_value.py`) :

{table(["Le champ", *(MODELS[x] for x in models), "Tous"],
       [[v, *(f"{by[x][0]}/{by[x][1]}" if x in by else "—" for x in models), f"{sum(a for a, _ in by.values())}/{sum(b for _, b in by.values())}"]
        for v, by in place.items()])}

D'où trois choix du format : une valeur commune est **devant** les colonnes ; elle est vraie pour **toutes** les lignes ; et
le niveau `names`, fait pour ces petits modèles, n'en écrit pas du tout.

## Texte abîmé ou coupé

Une seule faute à la fois, à chaque endroit possible, sur les données du test de 60 questions. Le lecteur la refuse-t-il ?

{table(["Faute", "Format", "Essais", "Refusés", "Autres données, sans alerte"],
       [[k, NAMES.get(f, f).strip("*") if f != "columns avec @end exigé" else "v2 `columns`, `@end` exigé", sum(x), x[0], x[1]] for k, by in hurt.items() for f, x in by.items()])}

- **L'indentation est fragile, mais ne trompe presque jamais.** Un espace de trop ou de moins, ou une ligne de données perdue, et
  le texte entier est refusé : l'en-tête annonce le nombre de lignes. Sur 143 384 autres textes, courts et pris au hasard, 99,9 %
  des indentations fausses et 97 % des lignes perdues l'étaient aussi
  ([section 7](AMTHE_ARBRE_V2_SPEC.md#7-lecture-stricte-et-lecture-tolérante)). Le risque est donc un texte illisible, par
  exemple après un copier-coller qui mange les espaces.
- **Exigez `@end` si le texte peut être coupé.** Sans elle, quelques coupures perdent la fin en silence. Un JSON coupé est toujours
  refusé.
- **Aucun des deux ne protège une valeur.** Un caractère effacé passe sans alerte {lost("un caractère effacé", "columns")} du temps, {lost("un caractère effacé", "json")} en JSON : l'Amthe répète
  moins, il a donc moins de quoi se contredire, et une faute dans un en-tête touche toute la table. Pour détecter une altération,
  joignez une empreinte (`amthe tree hash`).

## Ce que ces mesures ne disent pas

- Peu de grands modèles ont répondu, sur un ou deux documents, et jamais au niveau `max`.
- Le tokenizer « Claude (ancien, public) » n'est pas celui des modèles Claude actuels, qui n'est pas publié.
- Les textes sont courts (des tables de 3 à 12 lignes pour les petits modèles, 51 au plus pour les grands) et les questions
  simples : trouver, relier, compter, additionner. Ni résumé, ni raisonnement.
- Un seul passage par modèle et par texte : l'écart d'une exécution à l'autre n'est pas mesuré pour les grands modèles.
- Le format est fait pour des données **écrites par un programme et lues par un modèle**. Faire écrire la v2 à un modèle
  n'a pas été mesuré, et les deux documents reçus jusqu'ici qu'aucun programme n'avait écrits ont été refusés, pour une petite faute
  chacun. Pour ça, voir la v1 et Amthe strict ([BENCHMARK_AMTHE.md](BENCHMARK_AMTHE.md)).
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
python3 scripts/tree_v2_bench/relations.py make    # pareil, puis : relations.py score
python3 scripts/tree_v2_bench/damage.py            # textes abîmés ou coupés
python3 scripts/tree_v2_bench/report.py
```

Les sources publiques et leurs empreintes sont dans `corpus.py`, les réponses brutes des modèles dans
`reading_<modèle>.jsonl`, `relations_<modèle>.jsonl` et `common_value_<modèle>.jsonl`, et le contrôle du banc dans
`control.json` (`SANS_MEMOIRE=1`)."""]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    text = page()
    if "--check" in sys.argv:
        sys.exit(PAGE.read_text(encoding="utf-8") != text)
    PAGE.write_text(text, encoding="utf-8")
    print(PAGE)
