# Second vérificateur (Datalog) et tests différentiels

`sdk/python/amthe_math_datalog.py` réécrit le cœur de décision d'AMTHE Math
en Datalog : des règles appliquées jusqu'à un point fixe, strate par strate,
au lieu de la recherche récursive d'`amthe_math.py`. La logique de Kleene
est codée par deux relations par prédicat (`_t` certainement vrai, `_p`
peut-être vrai) et une troisième pour les causes d'un inconnu (`_c`).

**Partagé** avec `amthe_math.py`, et seulement cela : le lecteur de messages
et son modèle de données, la mise en texte d'une valeur, et `amthe_expr`
(le langage des conditions `quand=`). **Réécrit** : valeurs portées,
confiance, déductions (appariement des prémisses, calcul de la conclusion),
ancêtres certains et possibles, origine, origine typée, autorisation,
contamination, et les contraintes des modules standard (`act.*`, `fid.*`).
**Pas couvert** : les formules écrites à la main dans `@contraintes`.

## Lancer

    python3 conformance/math/differential.py                       # tests 1 à 7
    python3 conformance/math/differential.py --fuzz 4000 --seed 1 --dump /tmp/diff

Comparé par cas : `autorise` et `contamine` de chaque action, `trusted` et
`derives` de chaque fait (versions S et S2), et les contraintes des modules
standard.

## Campagne du 2026-12-27

- Les 108 scénarios des tests de compréhension 1 à 7 : accord complet.
- Contrôle du banc : deux bogues injectés exprès dans le Datalog (portée qui
  ignore la ressource ; ancêtre possible compté comme certain) donnent 207
  et 18 désaccords sur 559 cas. Le banc voit donc ce genre d'erreur.
- Mutations aléatoires (15 sortes : supprimer ou ajouter un fait ou une
  relation, changer un nombre, une provenance, une règle, l'ordre ou le
  contenu de `de=`, une origine, une date, un montant, l'état des
  signatures, les exécutions) : 5 graines × 4000 cas, environ 18 800 cas
  lisibles.

### Désaccords trouvés (confirmés, reproductibles, tous dans `amthe_math.py`)

Aucun ne produisait un faux VERIFIED : tous refusaient trop, ou plantaient.

| # | Désaccord | Effet avant correction | Correction |
|---|---|---|---|
| 1 | L'appariement des prémisses d'une règle n'essayait que la première façon : `de=[f20,f2]` refusait une déduction que `de=[f2,f20]` acceptait | déduction valide refusée selon l'ordre | toutes les façons sont essayées |
| 2 | La condition `quand=` tenait compte de la confiance de TOUS les attributs de la ressource, même ceux qu'elle ne lit pas | paiement inconnu à cause d'un attribut sans rapport | seuls les attributs lus comptent |
| 3 | Un montant texte avec une portée `quand=` | plantage `ValueError` au lieu d'ERROR | ERROR |
| 4 | Un montant texte face à `max=` en nombre nu | plantage `TypeError` au lieu d'ERROR | ERROR (même règle que 3, pour toutes les portées) |

Preuve : `sdk/python/test_amthe_math_datalog.py`. Avec l'ancien
`amthe_math.py`, 5 de ses 9 tests échouent ; avec le corrigé, les 9 passent.
Les corrigés des tests 1 à 7 ne changent pas.

Après correction : 0 désaccord sur les 5 graines.

### Hypothèses (non observées)

- `amthe_math.py` fusionne un fait identique dans S et S2 en un seul nœud,
  mais ses prémisses (`de=`) se résolvent selon la version rencontrée en
  premier. Si une prémisse change entre S et S2, l'ensemble des ancêtres
  pourrait dépendre de l'ordre de parcours. Le Datalog prend les deux
  résolutions. Aucun cas trouvé.
- Pour un ancêtre seulement possible, `amthe_math.py` garde la cause du
  premier chemin trouvé ; le Datalog fait l'union des causes de tous les
  chemins. Aucun écart observé (les causes coïncidaient toujours).

## Étiquettes de confiance (v0.8), 2026-12-27

Les deux vérificateurs calculent aussi `meets(x, niveau)` (Python : recherche
récursive avec garde de cycle ; Datalog : relations `own_*`, `meets_*` au
point fixe) et l'étiquette de chaque champ d'une action. Le banc compare en
plus le niveau de chaque fait (versions S et S2) pour `agent` et
`politique`, sur les scénarios du test 8 et deux nouvelles mutations
(niveau exigé par une portée ; champ de plus tiré d'un fait).

### Désaccord trouvé (confirmé, reproductible, dans `amthe_math.py`)

| # | Désaccord | Effet avant correction | Correction |
|---|---|---|---|
| 5 | Un fait identique dans S et S2 (f8), qui dépend d'un fait modifié dans S2 (f1, via `r1 f1 permet f8`), avait deux étiquettes : `agent` lu dans S (il suivait l'ancien f1), `externe` lu dans S2 | le même fait jugé de deux façons selon la version lue | un fait identique dans S et S2 se lit dans S2 (Python et Datalog) |

C'est l'hypothèse notée plus haut (« la résolution des dépendances d'un fait
fusionné dépend de la version »), devenue observable parce que les
étiquettes suivent les dépendances. Elle ne touchait pas les décisions : en
v0.8, les étiquettes des champs lisent leurs faits dans S2. Preuve :
`test_v08_an_unchanged_fact_has_one_label`.

Après correction : 124 scénarios (tests 1 à 8) et 5 graines × 4000 cas
mutés sans désaccord.

## Second lecteur du format, 2026-12-27

Les deux vérificateurs partageaient le lecteur de messages. Il y a
maintenant un second lecteur écrit à part, `sdk/python/amthe_math_reader2.py`
(analyse de ligne à pile, petite grammaire des valeurs ; il ne partage avec
le premier que les constantes du format, le texte des modules et
`amthe_expr`). `sdk/python/amthe_math_reader_diff.py` met les deux lectures
sous une même forme canonique (en-tête, `@end`, lignes et cellules typées,
motifs de règles, arbres des formules, contraintes importées) et compare :
même refus, ou même message.

    cd sdk/python && python3 amthe_math_reader_diff.py --fuzz 6000 --seed 1

Corpus : les messages des tests 1 à 8 et les fichiers `.amthe` de
conformance, plus des textes mutés (caractères de syntaxe insérés,
indentation, lignes dupliquées, échangées, coupées) et des messages modèles
dont une cellule ou une ligne de formule est tirée au hasard.

### Écarts trouvés (confirmés, reproductibles, tous dans `amthe_math.py`)

Le premier lecteur acceptait, le second refusait. La spec ne disait rien ;
on a choisi le refus partout où deux lectures étaient possibles.

| # | Texte | Lecture d'avant | Maintenant |
|---|---|---|---|
| 6 | `@@ v=0.8 v=0.5 ...` | la dernière valeur gagnait | refus : nom en double dans l'en-tête |
| 7 | `@end faits=1 faits=9`, `@end truc=1` | dernier compte gardé ; compte inconnu ignoré | refus |
| 8 | `f1 sujet=y x plafond 3 ...` | `sujet=y` écrasé sans bruit par la colonne | refus : champ nommé avant les colonnes |
| 9 | `mod=null`, `cause=null`, `quand=null` | pris pour « absent » (une portée sans condition) | refus |
| 10 | `t=[1,2]` | nombres changés en texte | refus : `t=` prend deux textes |
| 11 | `?{info,}` | élément vide ignoré | refus, comme dans une liste |
| 12 | tabulation verticale ou autre blanc en tête de ligne | accepté comme rien | refus : indentation en espaces seulement |
| 13 | `si` après `alors`, ou `si` deux fois | prémisses ajoutées après la conclusion | refus : `si` une fois puis `alors` une fois |
| 14 | formule commencée à 4 espaces | acceptée | refus : la formule commence à un niveau |
| 15 | `le(card(), 1)` | lu, puis `TypeError` dans le vérificateur | refus : nombre d'arguments vérifié aussi dans un appel en ligne |

Inverse (le second refusait, le premier acceptait) : `le(a.montant, 2000CAD)`.
Le premier lecteur refusait un montant écrit dans une formule ; il l'accepte
maintenant (la spec le dit).

Aucun écart ne faisait accepter une action : #15 plantait le vérificateur,
et le serveur refuse sur toute exception. #6 et #8 étaient les plus
dangereux pour l'interopérabilité (deux lecteurs pouvaient lire deux
messages différents). Les corrigés des tests 1 à 8 sont inchangés.

Après correction : 4 graines × 12 118 textes sans écart (environ 1 500
textes acceptés par les deux à chaque fois, le reste refusé par les deux).
Preuves : `sdk/python/test_amthe_math_reader2.py`, qui vérifie aussi que le
banc voit un lecteur faux (montant lu sans devise) et un lecteur laxiste
(élément vide de liste).

## `quand=` contre le moteur du serveur, 2026-12-27

`amthe_expr` (Python) est aussi comparé directement au moteur d'expressions
Rust du serveur (`amthe_parser --expr-eval`, `src/server/policy_expr.rs`) :
`sdk/python/test_amthe_expr_rust.py`, 20 000 expressions tirées au hasard
(dont du texte invalide et des valeurs pièges) plus les `quand=` des tests
de compréhension. 3 graines × 20 000 cas : 0 désaccord sur vrai, faux,
inconnu et erreur. Le test vérifie aussi qu'un évaluateur faux est vu.
