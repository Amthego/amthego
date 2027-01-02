# AMTHE MASTER : l'architecture, et où elle en est

*2 janvier 2027. Ce que demande AMTHE Adaptive, ce que le code fait déjà, et ce qui manque.*

AMTHE MASTER est une architecture, pas un nouveau format. Elle tient en une phrase : **une seule grammaire, et pour chaque
donnée l'écriture la moins chère qui reste exacte et bien lue.** La grammaire est celle de
l'[arbre v2](AMTHE_ARBRE_V2_SPEC.md).

## 1. La règle

L'ordre compte :

1. **Fidélité.** Le texte relu redonne exactement les données. Sinon l'écriture est éliminée, quelle que soit sa taille.
2. **Compréhension.** Des modèles répondent à des questions sur le texte, et on compte les bonnes réponses. Une syntaxe
   qui a l'air lisible ne prouve rien.
3. **Compression.** Parmi les écritures qui restent, la moins chère en tokens.

```text
E* = argmin T(E, M)    parmi les E où   relire(E) = données   et   lecture(E, M) ≥ seuil
```

T compte les tokens, consigne comprise. M est le modèle qui va lire.

## 2. Un document

Un dialogue et ses émotions, une vidéo, des mesures, un trajet, des faits avec leur source, des étapes et des permissions :

```
@ document=livraison-418 version=0.1 langue=fr-CA date=2027-01-02
@messages[4] id heure de texte intention émotion{nom statut force}
m1 09:02 Anne "Enfin ! Il était temps." remercier {soulagement inférée 0.7}
m2 09:03 robot-7 "Colis déposé devant la porte." informer null
m3 09:05 Anne "Bravo, en plein dans la neige..." "se plaindre" {colère inférée 0.6} ironie=true
m4 09:06 Anne "Je suis fâchée." "se plaindre" {colère déclarée ?}
@vidéo[3] source=cam-2.mp4 début fin objet action confiance
12.4 15.5 robot-7 s'arrête 0.98
15.5 19.2 robot-7 "dépose le colis" 0.95
19.2 21.3 colis glisse 0.61
@température[4] unité=°C erreur=0.5 heure valeur
09:00 -11.5
09:02 -11.8
09:04 ?{cause=info}
09:06 -12.1
@trajet[3] unité=m t x y z
0 0 0 0
5 4.2 0.1 0
12 9.8 1.4 0.3
@faits[4] id affirmation statut source
f1 "colis livré" signé robot-7
f2 "colis dans la neige" déclaré m3
f3 "colis sec" estimé température confiance=0.4
f4 "f2 et f3 se contredisent" déduit [f2 f3]
@étapes[2] id état
@essais[3]^étapes heure résultat
retour fait
 09:10 "porte fermée"
 09:25 "colis repris"
échange prévu
 14:00 ?{cause=evenement}
@droits[3] agent action permis
robot-7 livrer true
robot-7 rembourser false
humain:anne rembourser true max=40.00CAD
@end messages=4 vidéo=3 température=4 trajet=3 faits=4 étapes=2 essais=3 droits=3
```

C'est un vrai texte de l'arbre v2 : les cinq SDK l'écrivent et le relisent à l'identique (il fait partie des
[vecteurs communs](../conformance/tree_v2/README.md)). 517 tokens, contre 821 en JSON compact (o200k).

- `?{cause=info}` : la sonde n'a rien transmis. `?{cause=evenement}` : il ne s'est encore rien passé. Ce sont les causes
  d'AMTHE Math.
- La dernière ligne est facultative. Elle coûte ici 26 tokens, et montre que rien ne manque : pour un lecteur qui
  l'exige, aucune coupure ne fait perdre des données en silence ([section 7](AMTHE_ARBRE_V2_SPEC.md#7-lecture-stricte-et-lecture-tolérante)).

### Qui peut rembourser ?

Le document dit ; il ne décide pas. f2 et f3 se contredisent, et `humain:anne` a le droit de rembourser : peut-elle le faire
maintenant ? C'est le travail d'[AMTHE Math](AMTHE_MATH_SPEC.md), avec deux règles signées par la boutique :

```
@portees: id source action
p4 s3 rembourser ressource=colis:* max=40.00CAD fenetre=[2027-01-02,2027-01-31] quand="resource.etat_retenu == 'mouille'" montant_de=[prix]
@deductions: id auteur
R1 s3
  si
    <c> depot neige
  alors
    <c> etat_retenu mouille
```

La contradiction est tranchée par la source, pas par un modèle : f2 est signé par Anne, f3 n'est qu'une estimation. Une
estimation ne peut ni servir de preuve, ni annuler une signature.

| Demande | Verdict |
|---|---|
| Anne rembourse 40.00CAD, une fois, en janvier | autorisé |
| 45.00CAD ; une deuxième fois ; en février ; ou par `robot-7` | refusé |
| la seule preuve est l'estimation | refusé |
| une autre source signée dit que le colis est sec | refusé : deux signatures opposées, à une personne de trancher |
| signature d'Anne impossible à vérifier, ou remboursement peut-être déjà fait | inconnu, donc rien ne part |

Le message complet est dans [`livraison418.amthe`](../conformance/math/livraison418.amthe) ; un test vérifie ces cas avec deux
vérificateurs écrits différemment. Deux choses à savoir :

- Anne signe le fait, pas la phrase de m3. Un modèle qui lit mal son ironie ne peut donc rien débloquer.
- Anne est à la fois la cliente et celle qui demande. C'est la boutique qui choisit de la croire sur parole jusqu'à 40.00CAD ;
  au-dessus, la même règle peut exiger la signature de quelqu'un d'autre.

## 3. Les profils

| Profil | Aujourd'hui |
|---|---|
| NAMES, COLUMNS, MAX | les trois niveaux du rédacteur : petits modèles, usage courant, le moins de tokens |
| HYBRID | toujours : dans un même document, chaque champ de chaque table a sa propre écriture (colonne, `nom=valeur`, valeur commune, modèle), choisie par son coût |
| NUMERIC, SPATIAL, TEMPORAL | des tables, avec l'unité et l'erreur dans l'en-tête |
| SEMANTIC | des tables de faits, avec leur statut et leur source |
| LOGIC | [AMTHE Math](AMTHE_MATH_SPEC.md) : règles, calculs, autorisations |
| BINARY | inutile pour l'instant : `columns` est en moyenne plus petit que MessagePack et CBOR, compressé ou non ([mesures](BENCHMARK_ARBRE_V2.md)) |

Le même lecteur lit tout. Passer d'une écriture à l'autre ne coûte donc rien et ne s'annonce pas.

## 4. Les registres sont des vocabulaires, pas des syntaxes

Une émotion, une molécule ou un plan de vol sont des données : des champs, des valeurs, des listes. La grammaire les porte
déjà. Une syntaxe par domaine se paierait trois fois : des règles à expliquer à chaque modèle, une lecture moins bonne
(chaque règle de plus fait baisser les petits modèles), et une grammaire de plus à tenir dans cinq langages.

Ce que les registres partagent, ce sont des noms de champs :

| Champ | Valeurs | Sert à |
|---|---|---|
| `statut` | explicite, déclaré, signé, déduit, estimé, externe, contredit | ne jamais confondre un fait et une supposition |
| `source` | un identifiant, ou une liste | savoir d'où vient l'affirmation |
| `confiance` | de 0 à 1 | dire à quel point on y croit |
| `unité`, `erreur` | `°C`, `0.5` | lire une mesure sans deviner |
| `?`, `null`, champ non écrit | `?{cause=info}` dit pourquoi | inconnu, rien, pas de tel champ : trois choses différentes |

Un domaine qui a déjà sa norme garde ses noms : GeoJSON pour la géographie, FHIR pour la santé, ISO 4217 pour les devises,
ISO 8601 pour les dates, UCUM pour les unités.

Signé ne veut pas dire vrai, et une émotion déduite n'est pas une émotion déclarée. Le format garde ces distinctions ; il ne
vérifie pas qu'on les a bien remplies (section 6, point 3).

## 5. Où en est chaque exigence

| Exigence | État | Preuve ou limite |
|---|---|---|
| Structure, types, nombres, textes, ordre des listes | **fait** | les 48 documents du banc de mesure, et des milliers de documents au hasard dans cinq langages, relus à l'identique. JavaScript ne distingue pas `1` et `1.0`. L'ordre des champs d'un objet n'est pas garanti, comme en JSON |
| Octets du fichier d'origine | non | les données sont exactes, pas les espaces du fichier. Pour signer : la [forme canonique](AMTHE_ARBRE_V2_SPEC.md#12-forme-canonique--signer-hacher-comparer) |
| Sens, cause, émotion, intention | hors du format | il garde exactement ce qui est écrit ; il ne peut pas garantir que c'est juste |
| Compréhension | **mesurée** en partie | GPT 6.2 et Gemini : 137 réponses justes sur 140 en `columns`. Petits modèles locaux : moins bien que le JSON, surtout sur des données imbriquées (49 % contre 75 %). [Mesures](BENCHMARK_ARBRE_V2.md). Pas mesurés : raisonnement, résumé, émotions |
| Compression | **mesurée** | sept tokenizers, documents gardés de côté, douze formats en plus du JSON |
| Moteur de choix | en partie | par champ et par table dans le rédacteur ; par sorte de données et par tâche dans `choose_format`, avec des taux de réussite mesurés. Le modèle qui lira n'y est pas encore un réglage |
| Validateur | **fait** | lecture stricte dans cinq langages, et un [vérificateur](../conformance/tree_v2/README.md) pour tout autre programme |
| Implémentations indépendantes | non | cinq langages, mais un seul auteur |
| Adaptateurs | JSON seulement | YAML, CSV, CBOR… : par leur JSON |
| Textes piégés ou coupés | **fait** | bornes de profondeur, de taille et de renvois ; tout écart à la grammaire est refusé, avec sa ligne ; `@end` pour les coupures. Une valeur altérée ne se voit pas sans empreinte, [comme en JSON](BENCHMARK_ARBRE_V2.md#texte-abîmé-ou-coupé) |
| Provenance, permissions, signatures | à côté du format | AMTHE Math (niveaux de confiance ; l'exemple de la section 2), jetons et reçus d'Amthego |
| Versions | **fait** | une version se reconnaît à la première ligne ; une syntaxe inconnue est refusée, jamais devinée |

## 6. Ce qui manque, dans l'ordre

1. **Mesurer plus de grands modèles.** GPT 6.2 et Gemini lisent `columns` presque sans faute ; restent Claude, Mistral, le
   niveau `max` et des documents plus longs. Le test se colle dans une conversation :
   [conformance/tree_v2/ia](../conformance/tree_v2/ia/README.md).
2. **Le modèle comme réglage du moteur.** `choose_format` choisit déjà la forme la moins chère parmi les mieux lues ; il lui
   faut ces mesures, modèle par modèle.
3. **Un vérificateur de vocabulaire.** Refuser un fait sans statut, une référence vers rien, une somme de deux devises.
4. **Une implémentation écrite par quelqu'un d'autre**, à partir de la spécification et des vecteurs.
5. **Images, sons, vidéos :** une référence, son empreinte et son analyse dans le texte ; jamais les octets.

Ensuite seulement, un domaine à la fois, avec quelqu'un qui s'en sert.

## 7. Les questions ouvertes

| Question | Réponse |
|---|---|
| Fidélité de chaque profil | la même pour tous : les données, exactement |
| Mesure de la compréhension | part de réponses exactes, mêmes questions pour chaque format, avec son intervalle à 95 % |
| Forme canonique de la représentation interne | les données JSON, plus l'inconnu ; RFC 8785 pour signer |
| Grammaire formelle | [section 2](AMTHE_ARBRE_V2_SPEC.md#2-grammaire) de la spécification |
| Coût d'un changement de syntaxe | nul : une seule grammaire |
| Compatibilité entre versions | [section 10](AMTHE_ARBRE_V2_SPEC.md#10-avec-la-v1) : le sens d'un texte ne change plus |
| Conformité des extensions | pas d'extension dans la v2 ; une règle nouvelle demande une nouvelle version |
| Seuils de compréhension | proposée : 95 %, et jamais moins que le JSON sur les mêmes questions. Grands modèles : `columns`. Petits modèles : JSON, ou `names` si c'est mesuré aussi bien |
| Données multimodales volumineuses | ouverte : référence et empreinte, à écrire |
| Références externes | portées comme des textes, jamais suivies |
| Données confidentielles | hors du format : permissions et coffre d'Amthego |
| Représentations avec perte | jamais dans le format |
