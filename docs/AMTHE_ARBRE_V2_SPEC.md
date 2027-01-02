# Amthe arbre v2 — spécification (2027-01-02)

Un document JSON en beaucoup moins de tokens, **sans perte**, fait pour être **lu** par un modèle de langage.
Un programme l'écrit, le modèle le lit.

Référence : `encode_tree_v2` et `decode_tree_v2` (`sdk/python/amthe_tree2.py`). Les SDK TypeScript, Go et Java
écrivent exactement les mêmes textes, et lisent et refusent exactement les mêmes (vecteurs communs :
`sdk/typescript/test/tree_v2_vectors.json`). Si ce texte et le code se contredisent, c'est un bug de ce texte. Chaque
exemple ci-dessous (un bloc Amthe, puis son JSON) est relu par `sdk/python/test_amthe_tree2.py`.

Mesures : [BENCHMARK_ARBRE_V2.md](BENCHMARK_ARBRE_V2.md). Pour faire **écrire** un modèle, gardez le JSON ou
l'[arbre v1](AMTHE_ARBRE_INDENTE_SPEC.md) : ils ont été mesurés pour ça, pas celui-ci.

## 1. En un coup d'œil

```amthe2
@ statut=ouvert
@commandes[4] devise=CAD url=https://x.io/c/{id} id client total envoi{ville code}
@lignes[3]^commandes article qte
c1 "Anne Roy" 12.5 {Laval H7A}
 clavier 2
 souris 1
c2 Cote 8 {Levis G6V}
c3 Morin 4 -
 ecran 9
c4 Gagnon 31 {Gaspe G4X} note="livrer avant 17 h"
```

```json
{"statut": "ouvert", "commandes": [
  {"id": "c1", "client": "Anne Roy", "total": 12.5, "envoi": {"ville": "Laval", "code": "H7A"}, "devise": "CAD",
   "url": "https://x.io/c/c1", "lignes": [{"article": "clavier", "qte": 2}, {"article": "souris", "qte": 1}]},
  {"id": "c2", "client": "Cote", "total": 8, "envoi": {"ville": "Levis", "code": "G6V"}, "devise": "CAD",
   "url": "https://x.io/c/c2"},
  {"id": "c3", "client": "Morin", "total": 4, "devise": "CAD", "url": "https://x.io/c/c3",
   "lignes": [{"article": "ecran", "qte": 9}]},
  {"id": "c4", "client": "Gagnon", "total": 31, "envoi": {"ville": "Gaspe", "code": "G4X"}, "devise": "CAD",
   "url": "https://x.io/c/c4", "note": "livrer avant 17 h"}]}
```

Une seule idée : **ce qui est pareil pour toutes les lignes est écrit une fois, devant**. Dans l'en-tête, un
`nom=valeur` vaut pour toutes les lignes ; un nom seul est une colonne, et chaque ligne donne ses cases dans cet
ordre. À la fin d'une ligne, un `nom=valeur` ne vaut que pour elle.

## 2. Grammaire

```ebnf
document = "@= " valeur | [ racine NL ] { section } ;
racine   = "@" " " nom "=" valeur { " " nom "=" valeur } ;
section  = en_tete NL { en_tete NL } { ligne NL } ;            (* la table, ses listes filles, puis les lignes *)
en_tete  = "@" [ chemin ] taille [ "^" parent { "," parent } ] { " " regle } { " " colonne } ;
taille   = "[" [ N ] "]" | "{" [ K ] "}" | "{" [ K ] "}" "[" [ N ] "]" ;
parent   = chemin | "@" | "." ;                                (* "@" : la liste racine ; "." : la racine *)
colonne  = nom [ "{" colonne { " " colonne } "}" ] ;
regle    = chemin "=" ( valeur | modele ) ;
ligne    = { " " } [ chemin "> " ] ( "." | mot { " " mot } ) ; (* une espace par niveau *)
mot      = case | chemin "=" ( valeur | "-" ) ;                (* les cases d'abord ; "-" : champ absent *)
case     = valeur | "-" | "{" mot { " " mot } "}" ;            (* accolades : un objet en colonnes *)
valeur   = "null" | "true" | "false" | nombre | texte | liste | objet | "?" [ objet ] ;
liste    = "[" [ valeur { " " valeur } ] "]" ;
objet    = "{" [ nom "=" valeur { " " nom "=" valeur } ] "}" ;
texte    = mot_nu | chaine_json ;
chemin   = nom { "." nom } ;
nom      = nom_nu | chaine_json ;
```

- Les mots d'une ligne sont séparés par des espaces, tabulations ou CR. Un LF finit la ligne. Une ligne vide ne
  compte pas.
- `nombre` : exactement un nombre JSON. `1`, `1.0` et `true` sont trois valeurs différentes ; `0.0` et `-0.0` aussi
  (sauf en JavaScript, qui n'écrit jamais le signe de zéro).
- `N` et `K` : au plus 15 chiffres, facultatifs (`[]`, `{}`), vérifiés s'ils sont là. Le crochet, lui, est obligatoire.
- Le rédacteur met les règles devant les colonnes ; le lecteur les accepte dans n'importe quel ordre.
- Le lecteur accepte aussi les valeurs en ligne de la v1 : `[a,b]`, `{nom:valeur}`.

## 3. Textes et guillemets

Un texte est écrit nu chaque fois que c'est sans ambiguïté, sinon en chaîne JSON.

| Où | Guillemets si le texte… |
|---|---|
| partout | est vide, vaut `-` `.` `?` `null` `true` `false`, contient `"`, une espace (de n'importe quelle sorte) ou un caractère de contrôle |
| comme valeur | ressemble à un nombre : `007`, `+1`, `.5`, `1e5` |
| dans une case | commence par `[` `{` `@` ou par `nom=` ; contient `=[` `={` `?[` `?{` |
| entre crochets ou accolades | contient `[` `]` `{` `}` `,` ; commence par `?` |
| comme nom | commence par `@` ; contient `[` `]` `{` `}` `^` `=` `,` `:` `>` `.` |
| dans une règle | commence par `[` `?` ; contient une accolade doublée (section 6) |

Deux endroits sont toujours lus comme du texte, donc `007` y reste nu : la clé d'une ligne (`{N}`), et la partie
variable d'un texte (section 6). Un texte nu ne porte aucun échappement : `C:\temp` est écrit tel quel.

Rien ne peut être collé à une valeur entre guillemets ou entre crochets : `"a"b` et `[1]x` sont des erreurs.

## 4. Tables

**Liste d'objets**, `[N]` :

```amthe2
@[3] id ok
1 true
2 false
3 -
```

```json
[{"id": 1, "ok": true}, {"id": 2, "ok": false}, {"id": 3}]
```

**Objet d'objets semblables**, `{N}`. La première colonne s'appelle toujours `key` : c'est la clé de l'objet.

```amthe2
@prix{3} key taux nom
CAD 1 "dollar canadien"
USD 1.37 "dollar americain"
EUR 1.6 euro
```

```json
{"prix": {"CAD": {"taux": 1, "nom": "dollar canadien"}, "USD": {"taux": 1.37, "nom": "dollar americain"},
          "EUR": {"taux": 1.6, "nom": "euro"}}}
```

**Objet de listes d'objets**, `{K}[N]` : K clés, N lignes en tout.

```amthe2
@ventes{3}[4] key art qte
lundi A7 2
lundi B1 5
mardi A7 1
jeudi C3 4
```

```json
{"ventes": {"lundi": [{"art": "A7", "qte": 2}, {"art": "B1", "qte": 5}], "mardi": [{"art": "A7", "qte": 1}],
            "jeudi": [{"art": "C3", "qte": 4}]}}
```

**Objet en colonnes**, `envoi{ville code}` : la case de la ligne donne ses valeurs entre accolades. `-` : l'objet
manque ; `null` ; `{}` : l'objet est là, vide.

**Liste fille**, `@lignes[3]^commandes` : ses lignes viennent sous leur parent, une espace plus loin. N compte toutes
les lignes, tous parents confondus. S'il y a plusieurs listes filles au même endroit, chaque ligne dit la sienne :

```amthe2
@depots[2] nom
@tags[2]^depots v
@bogues[3]^depots n etat
amthego
 tags> v1
 tags> v2
 bogues> 7 ouvert
 bogues> 9 clos
castle
 bogues> 3 clos
```

```json
{"depots": [{"nom": "amthego", "tags": [{"v": "v1"}, {"v": "v2"}],
             "bogues": [{"n": 7, "etat": "ouvert"}, {"n": 9, "etat": "clos"}]},
            {"nom": "castle", "bogues": [{"n": 3, "etat": "clos"}]}]}
```

**Arbre récursif** : une table peut être sa propre parente, et aussi celle de la racine (`.`).

```amthe2
@menu[6]^.,menu nom
Fichier
 Recent
  a.txt
  b.txt
 Quitter
Aide
```

```json
{"menu": [{"nom": "Fichier", "menu": [{"nom": "Recent", "menu": [{"nom": "a.txt"}, {"nom": "b.txt"}]},
                                      {"nom": "Quitter"}]}, {"nom": "Aide"}]}
```

**Racine.** `@ nom=valeur …` : les champs simples du document, toujours en premier. Une liste rangée dans un objet
est nommée par son chemin (`@api.routes[2]`). Un document qui n'est ni une table ni un objet avec des champs est une valeur seule :

```amthe2
@= [a 1 null]
```

```json
["a", 1, null]
```

Un élément de liste sans rien à écrire est `.`. Une liste vide est une valeur (`lignes=[]`), pas une table.

## 5. L'inconnu

Comme en v1, « inconnu » n'est ni `null` ni un champ absent.

```amthe2
@patients[4] id pouls
p1 72
p2 null
p3 ?
p4 ?{sigma=0.3}
```

```json
{"patients": [{"id": "p1", "pouls": 72}, {"id": "p2", "pouls": null}, {"id": "p3", "pouls": {"$unknown": {}}},
              {"id": "p4", "pouls": {"$unknown": {"sigma": 0.3}}}]}
```

## 6. Règles d'un en-tête

`chemin=texte` dans un en-tête donne un champ à toutes les lignes. Trois sortes :

| Règle | Sens |
|---|---|
| `devise=CAD` | valeur commune à toutes les lignes (n'importe quelle valeur, même `tags=[a b]`) |
| `url=https://x.io/{id}` | modèle : `{id}` est la valeur d'`id` sur la ligne, `{^id}` celle de la ligne parente, `{key}` la clé |
| `jour=2026-11-{}T00:00:00Z` | partie : le champ est **aussi** une colonne, et sa case ne porte que ce que `{}` remplace |

```amthe2
@depots[2] nom
@fichiers[3]^depots lien=https://x.io/{^nom}/{chemin} jour=2026-11-{}T00:00:00Z chemin jour
amthego
 a.py 03
 b.py 08
castle
 c.rs 15 lien=null
```

```json
{"depots": [{"nom": "amthego", "fichiers": [
               {"chemin": "a.py", "jour": "2026-11-03T00:00:00Z", "lien": "https://x.io/amthego/a.py"},
               {"chemin": "b.py", "jour": "2026-11-08T00:00:00Z", "lien": "https://x.io/amthego/b.py"}]},
            {"nom": "castle", "fichiers": [{"chemin": "c.rs", "jour": "2026-11-15T00:00:00Z", "lien": null}]}]}
```

1. **La ligne gagne toujours.** Une règle ne remplit que ce que la ligne n'a pas dit. `devise=USD` sur la ligne
   change la valeur, `devise=-` enlève le champ. Un objet écrit `-`, `null` ou `{}` est fermé : aucune règle n'y
   ajoute un champ.
2. **Un modèle ne cite que du visible** : un texte ou un nombre écrit sur la ligne, par une case ou un `nom=`. Citer
   un champ donné par une autre règle est une erreur. Un champ rangé dans un objet écrit en ligne ne compte pas. Si
   la valeur citée manque, ou est `true`, `null`, une liste ou un objet, la règle ne dit rien pour cette ligne.
3. **Un nombre est cité comme il est écrit** : `1.0` donne `1.0`, pas `1`.
4. **Seul et nu, `{id}` est la même valeur**, avec son type (`code={id}` : le nombre 7 reste un nombre). Entre
   guillemets, `"{id}"` est son texte. `{key}` seul est un entier si la clé en est un (au plus 15 chiffres, sans zéro
   devant), sinon le texte de la clé.
5. `{{` et `}}` sont des accolades. Un modèle a au plus 8 renvois. `{}` est seul dans sa règle.

## 7. Lecture stricte et lecture tolérante

**Strict** (défaut) : tout écart est une erreur, avec son numéro de ligne. Par exemple : nombre annoncé faux, case
manquante ou en trop, champ écrit deux fois, guillemets ou crochets non fermés, indentation sans parent, parent non
déclaré, règle impossible.

**Tolérant** (`lenient=True`) n'assouplit que ceci, avec un avertissement (sauf pour l'indentation) :

| Écart | Effet |
|---|---|
| nombre de lignes ou de clés faux | lu quand même |
| dernières cases absentes | ces champs manquent |
| `nom=` sans rien après | texte vide |
| largeur d'indentation | acceptée si elle est cohérente |

**Ce que la lecture stricte ne voit pas**, comme un JSON : un caractère changé à l'intérieur d'une valeur. Et un
texte coupé au milieu de sa toute dernière case reste lisible. Mesuré sur 143 384 textes abîmés au hasard : 97 % des
coupures, 97 % des lignes perdues, 100 % des lignes doublées et 99,9 % des indentations fausses sont refusées, mais
seulement la moitié des caractères changés. Si le texte traverse un endroit peu sûr, signez-le.

## 8. Bornes contre les textes piégés

| Borne | Valeur |
|---|---|
| imbrication (valeurs, chemins, lignes) | 100 niveaux |
| chiffres d'un entier | 4 300 (JavaScript : ce qui tient dans un `double`) |
| ce que les règles peuvent produire | 50 millions de caractères par texte (`max_expanded`) |
| renvois dans un modèle | 8 |

Sans la troisième borne, une règle d'un Mo et 100 000 lignes courtes produiraient 100 Go. Le compte ajoute 16 par nom
du chemin pour chaque règle examinée, et la taille de la valeur pour chaque règle appliquée.

## 9. Ce que le rédacteur choisit

Le lecteur lit tout, sans réglage. Le rédacteur a trois niveaux, tous avec les modèles `{id}` dans l'en-tête.

| Niveau | Ce qu'il écrit | Pour |
|---|---|---|
| `names` | au plus trois cases par ligne (la clé compte), puis chaque champ nommé ; aucune valeur commune dans l'en-tête | les petits modèles : ils perdent le compte des colonnes dans une table large |
| `columns` (défaut) | toutes les colonnes utiles ; les valeurs communes dans l'en-tête | les autres modèles |
| `max` | plus les parties `{}` | le moins de tokens ; un petit modèle répond parfois le morceau au lieu du texte entier |

Pour chaque champ, le rédacteur compare le coût de chaque écriture (`nom=` sur chaque ligne, colonne, valeur
commune, modèle, partie) avec une estimation de tokens indépendante du modèle visé, et garde la moins chère.
- **Une valeur commune est devant les colonnes, et vraie pour toutes les lignes.** Sur 144 réponses
  (36 questions à quatre petits modèles) : 100 justes quand elle est devant, 89 derrière, 120 si chaque ligne la répète. Le format
  permet des exceptions (`devise=USD` sur une ligne), mais le rédacteur n'en écrit pas : ces modèles répondent alors
  l'exception pour les autres lignes (51 bonnes réponses sur 144, contre 127 quand chaque ligne la porte).
- Un modèle `{id}` doit être vrai sur au moins trois lignes sur quatre ; les autres portent leur valeur.
- Un objet devient des colonnes s'il est là sur au moins la moitié des lignes, avec presque toujours les mêmes champs.
- Un début ou une fin commune n'est jamais coupé dans un mot ; une unité collée à un nombre (`12px`, `00Z`) est un
  mot à part.

Tout autre rédacteur est libre de ses choix : un texte est valide dès que la lecture stricte l'accepte.

**Consigne.** `tree_v2_guide(texte)` donne une phrase, et les seules règles du texte qui ne se devinent pas, en
anglais : de 9 à 115 tokens. À mettre devant les données. Sur un petit document elle peut coûter autant que le format
fait gagner ; donnée une fois pour plusieurs documents, elle ne compte plus.

## 10. Avec la v1

Les deux versions se reconnaissent à leur première ligne en `@`, sans rien ajouter au texte : un en-tête v1 a toujours
`:`, un en-tête v2 jamais ; la racine v1 est `@@`, celle de la v2 est `@` suivi d'une espace ou de `=`. Un lecteur
qui ne connaît que la v1 **refuse** un texte v2, il ne le lit jamais de travers.

`decode_tree_indented` lit les deux. `encode_auto` n'écrit la v2 que si on la demande (`forms=["arbre2"]`) : les
lecteurs jusqu'à la version 0.2.19 ne la connaissent pas.

L'ordre des champs d'un objet n'est pas garanti, comme en JSON.

## 11. Dans chaque langage

| | Écrire | Lire | Consigne |
|---|---|---|---|
| Python | `encode_tree_v2(data, level="columns")` | `decode_tree_v2(text, lenient=False, warnings=None)` | `tree_v2_guide(text)` |
| TypeScript | `encodeTreeV2(data, level)` | `decodeTreeV2(text, { lenient, warnings })` | `treeV2Guide(text)` |
| Go | `EncodeTreeV2(data, level)` | `DecodeTreeV2(text, TreeV2Options{...})` | `TreeV2Guide(text)` |
| Java | `TreeV2.encode(data, level)` | `TreeV2.decode(text, lenient, warnings)` | `TreeV2.guide(text)` |
| Rust ([`sdk/rust`](../sdk/rust/README.md)) | `encode(&data, level)`, `encode_json(json, level)` | `decode(text)`, `decode_with(text, options)` | `guide(text)` |
| Terminal | `amthe tree encode --v2 [--level …]` | `amthe tree decode` | `amthe tree guide --v2` |
