# Arbre Amthe v2 : mesures (2027-01-02)

Page écrite par `scripts/tree_v2_bench/report.py` à partir des résultats bruts du même dossier : aucun chiffre n'est
tapé à la main. Le format : [AMTHE_ARBRE_V2_SPEC.md](AMTHE_ARBRE_V2_SPEC.md).

## En bref

25 vrais documents gardés de côté pendant la conception : la façon d'écrire n'a pas été retouchée après les avoir mesurés.
Moyenne par document, en tokens OpenAI (o200k) ; plus petit = mieux. La consigne, elle, a été raccourcie ensuite, d'après
le banc de lecture.

| Format | % du JSON compact | Consigne comprise | Relus à l'identique |
|---|---|---|---|
| PLOON | 52,4 | — | 0/25 |
| **v2 `max`** | 69,4 | 71,7 | 25/25 |
| **v2 `columns`** | 72,1 | 73,9 | 25/25 |
| ZON | 80,0 | — | 14/25 |
| TRON | 82,9 | — | 25/25 |
| Tauq | 84,2 | — | non vérifié |
| Amthe v1 | 85,1 | 105,8 | 25/25 |
| **v2 `names`** | 86,5 | 87,3 | 25/25 |
| GCF | 90,1 | — | non vérifié |
| PAKT | 94,9 | — | 22/25 |
| TOON | 95,3 | 96,8 | 25/25 |
| JSON compact | 100,0 | — | 25/25 |
| YAML | 121,6 | — | 25/25 |
| XML | 145,3 | — | 3/25 |
| JSON indenté | 146,4 | — | 25/25 |
| MessagePack, en base64 | 224,7 | — | 25/25 |
| CBOR, en base64 | 226,7 | — | 25/25 |

- **Tokens : c'est le plus court des formats sans perte mesurés ici.** `columns` prend 28 % de tokens de moins que le JSON
  compact, `max` 31 %, la v1 15 %. Le meilleur autre format relu à l'identique partout, TRON : 17 %.
  PLOON est plus court, mais il perd des champs.
- **Octets : plus petit aussi que les formats binaires.** `columns` prend 66 % des octets du JSON compact, MessagePack 82 %,
  CBOR 83 % ; compressés par gzip : 94 %, 104 % et 102 %.
- **Lecture : `names` se lit presque comme le JSON, `columns` comme TOON, `max` nettement moins bien.** Les mêmes
  48 questions à 4 modèles locaux de 2 à 4 milliards de paramètres, soit 192 réponses par format :
  JSON 95 % ± 3 de bonnes réponses, `names` 91 % ± 4, TOON 85 % ± 5, v1 75 % ± 6, `columns` 85 % ± 5,
  `max` 56 % ± 7.
- **Aucun grand modèle n'a été testé.** Ce banc compare des façons d'écrire ; il ne dit pas ce qu'un grand modèle en lit.
- **Consigne** : de 9 à 99 tokens, selon les règles employées. Avec elle, le gain moyen de `columns` tombe à 26 %,
  et aucun document ne devient plus long que le JSON.
  Une première consigne expliquait aussi ce qui se devine (colonnes, `nom=valeur`) : `columns` était lu à 79 % ± 6,
  contre 85 % ± 5 avec la consigne courte et 85 % ± 5 sans consigne.

## Tokens

Moyenne par document, en % des tokens du JSON compact du même document.

### 25 documents gardés de côté

| Format | OpenAI o200k | Claude (ancien, public) | Gemini | Llama 3 | Qwen 3 | DeepSeek V3 | Mistral Nemo | Relus à l'identique |
|---|---|---|---|---|---|---|---|---|
| PLOON | 52,4 | 51,6 | 53,9 | 53,1 | 55,7 | 50,7 | 53,6 | 0/25 |
| **v2 `max`** | 69,4 | 66,3 | 71,9 | 70,2 | 73,0 | 68,2 | 70,6 | 25/25 |
| **v2 `columns`** | 72,1 | 69,3 | 75,1 | 72,9 | 76,1 | 70,8 | 73,6 | 25/25 |
| ZON | 80,0 | 83,4 | 84,2 | 80,8 | 83,2 | 80,0 | 82,1 | 14/25 |
| TRON | 82,9 | 83,0 | 84,8 | 83,4 | 85,8 | 81,8 | 84,0 | 25/25 |
| Tauq | 84,2 | 79,8 | 88,6 | 85,4 | 87,8 | 82,4 | 84,8 | non vérifié |
| Amthe v1 | 85,1 | 85,0 | 87,6 | 86,0 | 88,2 | 84,4 | 86,3 | 25/25 |
| **v2 `names`** | 86,5 | 84,9 | 88,8 | 87,3 | 89,3 | 84,9 | 86,8 | 25/25 |
| GCF | 90,1 | 88,0 | 91,4 | 90,9 | 92,5 | 88,1 | 90,1 | non vérifié |
| PAKT | 94,9 | 88,8 | 94,0 | 96,2 | 95,1 | 92,8 | 92,1 | 22/25 |
| TOON | 95,3 | 90,8 | 97,6 | 96,6 | 97,4 | 92,7 | 93,9 | 25/25 |
| YAML | 121,6 | 105,1 | 118,8 | 123,2 | 118,8 | 117,7 | 113,8 | 25/25 |
| XML | 145,3 | 145,6 | 137,6 | 146,3 | 139,1 | 144,1 | 136,5 | 3/25 |
| JSON indenté | 146,4 | 138,0 | 151,2 | 148,0 | 140,8 | 139,7 | 135,6 | 25/25 |
| MessagePack, en base64 | 224,7 | 206,6 | 188,4 | 242,3 | 219,8 | 214,7 | 220,0 | 25/25 |
| CBOR, en base64 | 226,7 | 208,2 | 190,1 | 245,2 | 222,1 | 216,2 | 223,5 | 25/25 |

### 23 documents qui ont servi à concevoir le format

| Format | OpenAI o200k | Claude (ancien, public) | Gemini | Llama 3 | Qwen 3 | DeepSeek V3 | Mistral Nemo | Relus à l'identique |
|---|---|---|---|---|---|---|---|---|
| **v2 `max`** | 58,8 | 56,5 | 62,5 | 59,8 | 63,5 | 57,6 | 61,0 | 23/23 |
| PLOON | 61,7 | 62,2 | 63,5 | 62,6 | 65,3 | 60,6 | 63,3 | 0/23 |
| **v2 `columns`** | 62,1 | 60,3 | 66,4 | 63,2 | 67,2 | 61,0 | 64,6 | 23/23 |
| TRON | 78,3 | 79,2 | 81,5 | 78,8 | 82,0 | 77,9 | 80,4 | 23/23 |
| ZON | 79,7 | 84,8 | 85,6 | 80,5 | 83,3 | 79,9 | 82,0 | 11/23 |
| **v2 `names`** | 80,0 | 82,1 | 82,7 | 81,4 | 83,4 | 79,7 | 80,6 | 23/23 |
| Amthe v1 | 82,0 | 81,4 | 84,3 | 83,2 | 85,5 | 81,5 | 83,0 | 23/23 |
| Tauq | 84,3 | 81,2 | 88,4 | 85,6 | 87,9 | 82,6 | 84,3 | non vérifié |
| GCF | 91,2 | 89,2 | 93,0 | 91,3 | 92,7 | 89,7 | 91,7 | non vérifié |
| PAKT | 97,8 | 89,9 | 96,4 | 99,1 | 97,3 | 95,7 | 94,3 | 19/23 |
| TOON | 102,4 | 94,1 | 104,0 | 104,0 | 103,4 | 99,5 | 99,0 | 23/23 |
| YAML | 118,5 | 103,5 | 118,0 | 120,5 | 117,5 | 115,5 | 112,1 | 23/23 |
| XML | 138,9 | 139,4 | 131,6 | 140,1 | 135,1 | 137,9 | 131,6 | 2/23 |
| JSON indenté | 155,5 | 148,5 | 162,8 | 157,5 | 149,8 | 150,7 | 143,3 | 23/23 |
| MessagePack, en base64 | 228,5 | 212,0 | 187,3 | 246,7 | 220,1 | 219,4 | 220,3 | 23/23 |
| CBOR, en base64 | 229,6 | 212,8 | 188,8 | 248,8 | 221,1 | 220,4 | 223,1 | 23/23 |

Le gain est plus grand ici : le format a été réglé sur ces documents. Le chiffre à retenir est celui des documents gardés
de côté. Huit d'entre eux (`crates_*`, `npm_axios`, `npm_express`, `npm_lodash`, `pypi_django`, `pypi_requests`,
`wd_adams`) servent aussi au banc du proxy MCP, dont le total en caractères a été vu pendant la conception.

### Ce que perdent les autres formats

Chaque format est écrit puis relu par sa propre bibliothèque (versions dans `package.json`). « Relus à l'identique »
compte les documents qui reviennent exactement pareils. Un format qui perd des données peut être plus court pour cette
seule raison.

- **PLOON** perd des champs : `{"t":"hello","n":3,"l":[1,2]}` devient `[l#2]();1:1|1;1:2|2`, sans `t` ni `n`.
- **XML** ne garde pas les types : un nombre ou un texte, une liste d'un seul élément ou un objet.
- **GCF et Tauq** : leurs lecteurs rendent des objets d'un autre type (`Map`, `BigInt`), que notre comparaison, stricte,
  refuse. Leur aller-retour n'est donc ni confirmé ni infirmé ici.
- **TONL** n'est pas mesuré : son paquet ne se charge pas tel quel.
- **CSV** n'écrit qu'un tableau simple, soit 8 documents sur 48. Sur ceux-là : CSV 56,9 % du JSON compact, `columns`
  52,7 %, `max` 46,0 %, TOON 61,2 %. CSV perd le nom qui entoure le tableau et confond un texte vide et une valeur absente.

### Document par document (tokens o200k, documents gardés de côté)

| Document | JSON compact | TOON | TRON | CSV | v1 | **v2 `names`** | **v2 `columns`** | **v2 `max`** | consigne `columns` |
|---|---|---|---|---|---|---|---|---|---|
| `voitures` | 2286 | 1217 | 1267 | 1172 | 1211 | 1715 | 1207 | 1053 | 9 |
| `manchots` | 2059 | 914 | 1003 | 859 | 1888 | 1701 | 750 | 750 | 9 |
| `vols` | 1875 | 1330 | 1382 | 1206 | 1260 | 1459 | 1256 | 964 | 9 |
| `orge` | 1213 | 838 | 871 | 734 | 694 | 755 | 543 | 543 | 9 |
| `chomage` | 2047 | 1508 | 1557 | 1453 | 1457 | 1600 | 1355 | 1014 | 9 |
| `personnes` | 2805 | 3050 | 2136 | — | 2127 | 2542 | 1897 | 1854 | 35 |
| `pays` | 3996 | 3623 | 2862 | — | 3422 | 3514 | 2765 | 2757 | 64 |
| `jenkins` | 3371 | 3712 | 2912 | — | 3304 | 3082 | 2329 | 2057 | 42 |
| `gsoc` | 6263 | 5869 | 5933 | — | 6218 | 6093 | 5735 | 5670 | 31 |
| `instruments` | 2798 | 3422 | 1233 | — | 1642 | 2218 | 1013 | 1013 | 35 |
| `npm_koa` | 20708 | 17949 | 18199 | — | 19931 | 20666 | 17088 | 16946 | 99 |
| `pypi_numpy` | 3651 | 3160 | 3205 | — | 3160 | 3354 | 2508 | 2189 | 41 |
| `gltf_robot` | 5019 | 5740 | 3834 | — | 4458 | 4519 | 3973 | 3967 | 38 |
| `carte_tiled` | 3338 | 3374 | 3338 | — | 3318 | 3314 | 3312 | 3312 | 9 |
| `package_react` | 2368 | 2579 | 2368 | — | 2284 | 2272 | 2272 | 2272 | 9 |
| `eslint` | 2121 | 2332 | 2113 | — | 2006 | 2059 | 2059 | 2059 | 9 |
| `datapackage` | 1342 | 1407 | 1299 | — | 1261 | 1240 | 1106 | 1106 | 74 |
| `crates_tokio` | 2545 | 2733 | 2208 | — | 2223 | 1967 | 664 | 619 | 48 |
| `crates_rand` | 1106 | 1283 | 898 | — | 917 | 877 | 771 | 748 | 9 |
| `npm_axios` | 418 | 453 | 418 | — | 389 | 380 | 380 | 380 | 9 |
| `npm_express` | 553 | 575 | 548 | — | 499 | 486 | 486 | 485 | 9 |
| `npm_lodash` | 211 | 215 | 210 | — | 192 | 186 | 186 | 186 | 9 |
| `pypi_django` | 932 | 863 | 824 | — | 842 | 808 | 750 | 747 | 31 |
| `pypi_requests` | 919 | 847 | 811 | — | 835 | 808 | 750 | 719 | 31 |
| `wd_adams` | 386 | 431 | 317 | — | 341 | 288 | 273 | 273 | 42 |

`columns` est le plus court des formats relus à l'identique partout sur 22 documents sur 25 ; CSV fait mieux que lui sur
3 des 8 tableaux simples des deux jeux. Les plus gros gains de `columns` : `crates_tokio` (−74 %), `instruments` (−64 %), `manchots` (−64 %), `orge` (−55 %). Les plus petits :
`carte_tiled` (−1 %), `eslint` (−3 %), `package_react` (−4 %), `gsoc` (−8 %) : du texte libre et des listes de nombres, où
il n'y a presque rien à mettre en commun.

## Octets

La place sur le disque ou sur le réseau, en % du JSON compact du même document, sans consigne. MessagePack et CBOR comptent ici
pour leurs vrais octets, pas pour leur base64 ; CBOR est écrit sous sa forme la plus courte.

| Format | Gardés de côté | après gzip | De conception | après gzip |
|---|---|---|---|---|
| PLOON | 39,0 | 60,8 | 44,8 | 75,4 |
| **v2 `max`** | 63,6 | 93,7 | 52,6 | 90,0 |
| **v2 `columns`** | 65,5 | 93,9 | 54,8 | 90,2 |
| ZON | 71,0 | 93,7 | 70,8 | 95,1 |
| TRON | 74,5 | 98,7 | 67,6 | 100,0 |
| GCF | 76,4 | 99,5 | 75,7 | 103,2 |
| Amthe v1 | 77,1 | 96,5 | 73,6 | 95,4 |
| Tauq | 78,4 | 96,9 | 83,0 | 99,4 |
| MessagePack | 82,0 | 103,7 | 80,7 | 106,3 |
| **v2 `names`** | 82,3 | 96,4 | 76,6 | 94,3 |
| CBOR | 83,0 | 101,7 | 80,7 | 104,0 |
| PAKT | 84,5 | 100,8 | 90,1 | 104,3 |
| TOON | 85,4 | 97,9 | 96,7 | 101,5 |
| JSON compact | 100,0 | 100,0 | 100,0 | 100,0 |
| YAML | 118,5 | 100,3 | 116,8 | 100,8 |
| XML | 153,2 | 109,9 | 138,2 | 107,9 |
| JSON indenté | 153,8 | 108,0 | 165,3 | 110,2 |

- `columns` écrit chaque nom de champ une fois ; MessagePack et CBOR le répètent à chaque ligne, comme le JSON.
- MessagePack est plus petit que `columns` sur 5 documents gardés de côté sur 25 (`gltf_robot`, `carte_tiled`, `package_react`, `eslint`, `npm_axios`), CBOR sur
  5 : des listes de nombres, des objets tous différents ou du texte libre.
- **Après gzip, l'écart est petit.** gzip trouve déjà les répétitions : pour de l'archivage, `columns` ne fait gagner que
  6 % de plus que le JSON. Son intérêt est ce qu'un modèle lit, et il ne lit pas du gzip.

## Lecture

4 petits modèles locaux, sans hasard (température 0), 4 tables de données fictives, douze questions par table : dix
« quelle est la valeur de ce champ », deux « quelle ligne a cette valeur ». Mêmes données et mêmes questions pour chaque
modèle et chaque format, précédées de la consigne réelle du format. Une réponse est juste si elle est exactement la valeur.

| Format | Tokens par texte | Gemma 4 E2B | Granite 4 3B | Ministral 3 3B | Qwen 3.5 4B | Tous |
|---|---|---|---|---|---|---|
| JSON compact | 546 | 90 % | 90 % | 100 % | 100 % | 95 % ± 3 |
| TOON | 390 | 75 % | 79 % | 94 % | 92 % | 85 % ± 5 |
| Amthe v1 | 611 | 65 % | 56 % | 92 % | 88 % | 75 % ± 6 |
| **v2 `names`** | 373 | 79 % | 88 % | 98 % | 100 % | 91 % ± 4 |
| **v2 `columns`** | 312 | 67 % | 81 % | 98 % | 94 % | 85 % ± 5 |
| **v2 `max`** | 294 | 50 % | 42 % | 65 % | 67 % | 56 % ± 7 |
| v2 `columns`, consigne longue | 344 | 65 % | 69 % | 90 % | 94 % | 79 % ± 6 |
| v2 `columns`, sans consigne | 297 | 62 % | 81 % | 100 % | 98 % | 85 % ± 5 |

Par genre de table, tous modèles ensemble (entre parenthèses : tokens par texte, consigne comprise) :

| Format | douze colonnes simples | objets imbriqués | valeurs presque toujours pareilles | adresses faites d'autres champs |
|---|---|---|---|---|
| JSON compact | 92 % (693) | 96 % (459) | 96 % (563) | 96 % (471) |
| TOON | 83 % (455) | 65 % (310) | 96 % (395) | 96 % (401) |
| Amthe v1 | 75 % (647) | 71 % (616) | 81 % (563) | 73 % (618) |
| **v2 `names`** | 81 % (514) | 90 % (372) | 98 % (415) | 96 % (193) |
| **v2 `columns`** | 83 % (414) | 69 % (329) | 92 % (312) | 96 % (193) |
| **v2 `max`** | 54 % (393) | 44 % (329) | 54 % (279) | 71 % (174) |
| v2 `columns`, consigne longue | 75 % (438) | 65 % (353) | 79 % (352) | 98 % (233) |
| v2 `columns`, sans consigne | 81 % (407) | 73 % (300) | 96 % (305) | 92 % (176) |

L'intervalle (±) est celui à 95 % d'une proportion ; deux formats dont l'écart est plus petit ne sont pas départagés.

Parmi les erreurs, la réponse était la valeur d'une autre colonne de la ligne, ou d'une autre ligne de la colonne :

| Format | Erreurs | autre colonne | autre ligne |
|---|---|---|---|
| JSON compact | 10 | 2 | 6 |
| TOON | 29 | 22 | 3 |
| Amthe v1 | 48 | 23 | 14 |
| **v2 `names`** | 17 | 6 | 6 |
| **v2 `columns`** | 29 | 15 | 7 |
| **v2 `max`** | 85 | 13 | 9 |
| v2 `columns`, consigne longue | 40 | 17 | 8 |
| v2 `columns`, sans consigne | 28 | 19 | 4 |

### Où écrire une valeur que toutes les lignes ont ?

Le même champ demandé pour chacune des douze lignes de trois tables (`common_value.py`) :

| Le champ | Gemma 4 E2B | Granite 4 3B | Ministral 3 3B | Qwen 3.5 4B | Tous |
|---|---|---|---|---|---|
| commune, derrière les colonnes | 2/36 | 24/36 | 33/36 | 30/36 | 89/144 |
| commune, devant les colonnes | 7/36 | 26/36 | 33/36 | 34/36 | 100/144 |
| commune, sur chaque ligne | 21/36 | 33/36 | 31/36 | 35/36 | 120/144 |
| avec exceptions, devant les colonnes | 4/36 | 5/36 | 18/36 | 24/36 | 51/144 |
| avec exceptions, sur chaque ligne | 32/36 | 27/36 | 33/36 | 35/36 | 127/144 |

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
`reading_<modèle>.jsonl` et `common_value_<modèle>.jsonl`.
