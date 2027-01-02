# Arbre Amthe v2 : mesures (2027-01-02)

Page écrite par `scripts/tree_v2_bench/report.py` à partir des résultats bruts du même dossier : aucun chiffre n'est
tapé à la main. Le format : [AMTHE_ARBRE_V2_SPEC.md](AMTHE_ARBRE_V2_SPEC.md).

## En bref

25 vrais documents gardés de côté pendant la conception. `columns` et `max` n'ont pas été retouchés après les avoir mesurés ;
la consigne et le niveau `names` l'ont été ensuite, d'après les questions de lecture seulement. Moyenne par document, en tokens
OpenAI (o200k) ; plus petit = mieux.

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
- **Lecture, grands modèles : GPT 6.2 et Gemini lisent `columns` presque sans faute**, 137 réponses justes sur 140
  (JSON : 129 sur 132). Un [test à coller](../conformance/tree_v2/ia/README.md), fait à la main ; Claude et Mistral restent à faire.
- **Lecture, petits modèles : moins bien que le JSON.** Tables simples, les mêmes 48 questions à 4 modèles locaux de 2 à 4 milliards de paramètres, soit 192 réponses
  par format : JSON compact 95 % ± 3, v2 `names` 91 % ± 4, v2 `columns` 85 % ± 5, TOON 85 % ± 5, Amthe v1 75 % ± 6, v2 `max` 56 % ± 7.
  Données imbriquées (commandes et leurs lignes, projets, tâches et étapes, champs absents ou nuls) : TOON 78 % ± 6, JSON compact 75 % ± 6, v2 `names` 74 % ± 6, v2 `columns` 49 % ± 7.
  Pour eux : le JSON, ou `names`.
- **Lecture, modèle local plus gros**, gpt-oss 20B (20 milliards de paramètres), sur les mêmes données imbriquées : TOON 24/24, JSON compact 24/24, v2 `names` 23/24, v2 `columns` 23/24.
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

### Grands modèles

Un test collé à la main dans une conversation, sans outil, et noté par `ia.py` :
[textes, questions et réponses reçues](../conformance/tree_v2/ia/README.md). Questions : valeurs, adresses à composer, lignes filles,
parents, comptes, sommes, et `null`, absent ou inconnu.

| Modèle | Test | v2 `columns` | JSON compact |
|---|---|---|---|
| GPT 6.2 | 40 questions | 40/40 | 40/40 |
| Gemini (version non notée) | 40 questions | 40/40 | 32/32 (8 adresses perdues à la copie) |
| GPT 6.2 | 60 questions, plus dures | 57/60 | 57/60 |

Les erreurs :

| Modèle | Question | Attendu | Répondu, v2 `columns` | Répondu, JSON |
|---|---|---|---|---|
| GPT 6.2 | Dans quel rayon est rangé le produit du lot L-6283 ? | C-15 | B-19 | B-19 |
| GPT 6.2 | Combien de commandes contiennent le produit P-82 ? | 8 | 6 | 6 |
| GPT 6.2 | Quelle est la somme des qte du produit P-76, toutes commandes ensemble ? | 51 | 40 | 40 |

- B-19 est le rayon du produit de la ligne suivante, dans la même commande : la bonne colonne, une ligne trop bas. Il manque 11 à la
  somme, la quantité d'une seule ligne.
- GPT a donné **les mêmes 60 réponses dans les deux formats**, erreurs comprises : rien ne montre que le format en soit la cause. Mais
  si la deuxième conversation se souvenait de la première, ce contrôle ne vaut rien : à refaire en conversation temporaire.

Un sans-faute à 40 questions permet d'affirmer au moins 91 % de bonnes réponses
(intervalle à 95 %), à 100 questions au moins 96 %.

### Petits modèles

**Ces chiffres ont été refaits le 2 janvier 2027.** Le banc avait un défaut : d'un texte au suivant, la bibliothèque gardait les
morceaux communs du texte d'avant, décalés, et deux textes presque pareils pouvaient se mélanger. Les questions ont été reposées.
Réponses identiques à celles d'avant : Gemma 4 E2B 484 sur 552, Ministral 3 3B 520 sur 552, Granite 4 3B 547 sur 552, Qwen 3.5 4B 48 sur 48. Sur les
tables simples, la moyenne d'un format a bougé d'au plus 0,5 point. Pour Qwen, lent et jamais touché, ces
48 questions ont suffi ; ses autres réponses d'avant sont gardées. Contrôle du banc corrigé, sur 78 questions : tout relire depuis
le début à chaque fois donne la même réponse 69 fois et 41 réponses justes, contre 39 pour le banc. Ce n'est pas le
banc, ce sont les arrondis : deux relectures complètes, qui ne diffèrent que par la taille des calculs, donnent la même réponse
20 fois sur 24. Un petit modèle hésite souvent entre deux réponses : ne lisez rien dans un écart de quelques points.

#### Tables simples

4 petits modèles locaux, sans hasard (température 0), 4 tables de données fictives, douze questions par table : dix
« quelle est la valeur de ce champ », deux « quelle ligne a cette valeur ». Mêmes données et mêmes questions pour chaque
modèle et chaque format, précédées de la consigne réelle du format. Une réponse est juste si elle est exactement la valeur.

| Format | Tokens par texte | Gemma 4 E2B | Granite 4 3B | Ministral 3 3B | Qwen 3.5 4B | Tous |
|---|---|---|---|---|---|---|
| JSON compact | 546 | 92 % | 90 % | 100 % | 100 % | 95 % ± 3 |
| TOON | 390 | 75 % | 79 % | 94 % | 92 % | 85 % ± 5 |
| Amthe v1 | 611 | 65 % | 56 % | 92 % | 88 % | 75 % ± 6 |
| **v2 `names`** | 373 | 77 % | 88 % | 98 % | 100 % | 91 % ± 4 |
| **v2 `columns`** | 312 | 71 % | 81 % | 96 % | 94 % | 85 % ± 5 |
| **v2 `max`** | 294 | 48 % | 42 % | 67 % | 67 % | 56 % ± 7 |
| v2 `columns`, consigne longue | 344 | 67 % | 69 % | 88 % | 94 % | 79 % ± 6 |
| v2 `columns`, sans consigne | 297 | 62 % | 81 % | 100 % | 98 % | 85 % ± 5 |

Par genre de table, tous modèles ensemble (entre parenthèses : tokens par texte, consigne comprise) :

| Format | douze colonnes simples | objets imbriqués | valeurs presque toujours pareilles | adresses faites d'autres champs |
|---|---|---|---|---|
| JSON compact | 92 % (693) | 96 % (459) | 98 % (563) | 96 % (471) |
| TOON | 83 % (455) | 65 % (310) | 96 % (395) | 96 % (401) |
| Amthe v1 | 75 % (647) | 71 % (616) | 81 % (563) | 73 % (618) |
| **v2 `names`** | 81 % (514) | 85 % (372) | 96 % (415) | 100 % (193) |
| **v2 `columns`** | 83 % (414) | 71 % (329) | 88 % (312) | 100 % (193) |
| **v2 `max`** | 52 % (393) | 44 % (329) | 56 % (279) | 71 % (174) |
| v2 `columns`, consigne longue | 79 % (438) | 62 % (353) | 79 % (352) | 96 % (233) |
| v2 `columns`, sans consigne | 81 % (407) | 73 % (300) | 96 % (305) | 92 % (176) |

L'intervalle (±) est celui à 95 % d'une proportion ; deux formats dont l'écart est plus petit ne sont pas départagés.

Parmi les erreurs, la réponse était la valeur d'une autre colonne de la ligne, ou d'une autre ligne de la colonne :

| Format | Erreurs | autre colonne | autre ligne |
|---|---|---|---|
| JSON compact | 9 | 2 | 5 |
| TOON | 29 | 22 | 3 |
| Amthe v1 | 48 | 23 | 14 |
| **v2 `names`** | 18 | 7 | 7 |
| **v2 `columns`** | 28 | 13 | 7 |
| **v2 `max`** | 85 | 14 | 10 |
| v2 `columns`, consigne longue | 40 | 20 | 7 |
| v2 `columns`, sans consigne | 28 | 19 | 4 |

#### Données imbriquées

`relations.py` : des commandes et leurs lignes, des projets avec leurs tâches et leurs étapes, et des fiches où un champ est
parfois absent, parfois nul. Questions par format : Gemma 4 E2B 72, Granite 4 3B 36, Ministral 3 3B 72, Qwen 3.5 4B 36.
Une phrase au lieu de la valeur demandée compte comme fausse, même si la valeur s'y trouve : 14 dans v2 `columns`, 1 dans v2 `names`.

| Format | Gemma 4 E2B | Granite 4 3B | Ministral 3 3B | Qwen 3.5 4B | Tous |
|---|---|---|---|---|---|
| TOON | 65 % | 72 % | 90 % | 83 % | 78 % ± 6 |
| JSON compact | 65 % | 58 % | 89 % | 81 % | 75 % ± 6 |
| **v2 `names`** | 68 % | 64 % | 78 % | 86 % | 74 % ± 6 |
| **v2 `columns`** | 35 % | 44 % | 54 % | 69 % | 49 % ± 7 |

Par genre de question, tous modèles ensemble :

| Question | TOON | JSON compact | **v2 `names`** | **v2 `columns`** |
|---|---|---|---|---|
| case d'une ligne fille | 86 % | 81 % | 89 % | 64 % |
| texte fait de l'id du parent | 75 % | 92 % | 92 % | 46 % |
| texte fait de l'id | 100 % | 100 % | 100 % | 100 % |
| compter les filles | 100 % | 71 % | 62 % | 29 % |
| additionner les filles | 38 % | 17 % | 21 % | 12 % |
| retrouver le parent | 96 % | 96 % | 96 % | 29 % |
| valeur, champs parfois absents | 96 % | 100 % | 96 % | 92 % |
| champ nul | 92 % | 92 % | 92 % | 75 % |
| champ absent | 25 % | 33 % | 21 % | 8 % |

- **Un petit modèle lit nettement moins bien `columns` ici.** Les colonnes d'une liste fille y sont annoncées une seule fois,
  tout en haut : il perd la colonne et le parent. TOON redit les colonnes et le nombre de lignes à chaque liste ; `names` écrit
  la liste sur la ligne de son parent, avec chaque nom, comme le JSON.
- Aucun format n'aide vraiment à additionner : ces modèles calculent mal. Faites calculer le programme.

#### Un modèle plus gros

gpt-oss 20B (20 milliards de paramètres) réfléchit brièvement avant de répondre. Sur deux de ces documents :
24/24 en TOON, 24/24 en JSON compact, 23/24 en v2 `names`, 23/24 en v2 `columns`. L'écart des petits modèles a presque disparu.

#### Où écrire une valeur que toutes les lignes ont ?

Le même champ demandé pour chacune des douze lignes de trois tables (`common_value.py`) :

| Le champ | Gemma 4 E2B | Granite 4 3B | Ministral 3 3B | Qwen 3.5 4B | Tous |
|---|---|---|---|---|---|
| commune, derrière les colonnes | 2/36 | 24/36 | 35/36 | 30/36 | 91/144 |
| commune, devant les colonnes | 6/36 | 27/36 | 35/36 | 34/36 | 102/144 |
| commune, sur chaque ligne | 27/36 | 34/36 | 35/36 | 35/36 | 131/144 |
| avec exceptions, devant les colonnes | 6/36 | 5/36 | 17/36 | 24/36 | 52/144 |
| avec exceptions, sur chaque ligne | 35/36 | 28/36 | 36/36 | 35/36 | 134/144 |

D'où trois choix du format : une valeur commune est **devant** les colonnes ; elle est vraie pour **toutes** les lignes ; et
le niveau `names`, fait pour ces petits modèles, n'en écrit pas du tout.

## Texte abîmé ou coupé

Une seule faute à la fois, à chaque endroit possible, sur les données du test de 60 questions. Le lecteur la refuse-t-il ?

| Faute | Format | Essais | Refusés | Autres données, sans alerte |
|---|---|---|---|---|
| un espace de retrait en moins | v2 `columns` | 69 | 69 | 0 |
| un espace de retrait en trop | v2 `columns` | 114 | 114 | 0 |
| une ligne perdue | v2 `columns` | 114 | 114 | 0 |
| texte coupé | v2 `columns` | 3403 | 3383 | 20 |
| texte coupé | v2 `columns`, `@end` exigé | 3408 | 3408 | 0 |
| texte coupé | JSON compact | 10006 | 10006 | 0 |
| un caractère effacé | v2 `columns` | 3404 | 958 | 2442 |
| un caractère effacé | JSON compact | 10007 | 3827 | 6180 |

- **L'indentation est fragile, mais ne trompe presque jamais.** Un espace de trop ou de moins, ou une ligne de données perdue, et
  le texte entier est refusé : l'en-tête annonce le nombre de lignes. Sur 143 384 autres textes, courts et pris au hasard, 99,9 %
  des indentations fausses et 97 % des lignes perdues l'étaient aussi
  ([section 7](AMTHE_ARBRE_V2_SPEC.md#7-lecture-stricte-et-lecture-tolérante)). Le risque est donc un texte illisible, par
  exemple après un copier-coller qui mange les espaces.
- **Exigez `@end` si le texte peut être coupé.** Sans elle, quelques coupures perdent la fin en silence. Un JSON coupé est toujours
  refusé.
- **Aucun des deux ne protège une valeur.** Un caractère effacé passe sans alerte 72 % du temps, 62 % en JSON : l'Amthe répète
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
`control.json` (`SANS_MEMOIRE=1`).
