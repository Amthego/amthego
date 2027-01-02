# Amthe arbre v2 — spécification

Un document JSON en beaucoup moins de tokens, **sans perte**, fait pour être **lu** par un modèle de langage.
Un programme l'écrit, le modèle le lit.

Version 2.0, 2027-01-02. En anglais : [AMTHE_TREE_V2_SPEC_EN.md](AMTHE_TREE_V2_SPEC_EN.md). Mesures :
[BENCHMARK_ARBRE_V2.md](BENCHMARK_ARBRE_V2.md). Pour écrire votre propre implémentation : section 13 et
[vecteurs de conformité](../conformance/tree_v2/README.md).

Les SDK Python, TypeScript, Go, Java et Rust écrivent exactement les mêmes textes, et lisent et refusent exactement les
mêmes. Si cette page et les vecteurs se contredisent, les vecteurs ont raison et c'est un bug de cette page. Chaque
exemple ci-dessous (un bloc Amthe, puis son JSON) est relu par `sdk/python/test_amthe_tree2.py`.

Pour faire **écrire** un modèle, gardez le JSON ou
l'[arbre v1](AMTHE_ARBRE_INDENTE_SPEC.md) : ils ont été mesurés pour ça, pas celui-ci. Gardez aussi le JSON entre deux
programmes, et pour un petit modèle (4 milliards de paramètres ou moins), qui lit moins bien celui-ci.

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
document = ( "@= " valeur | { racine NL } { section } ) [ fin ] ;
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
fin      = "@end" { " " chemin "=" N } ;                       (* la derniere ligne, section 7 ; N : les lignes de la table *)
```

- Un LF finit la ligne. Ses mots sont séparés par des espaces, tabulations ou CR. Une ligne vide ne compte pas.
- Un mot va jusqu'au bout de ses guillemets, et du crochet qui s'ouvre à son début ou après `=` ou `?`.
- `nombre` : exactement un nombre JSON. `1`, `1.0` et `true` sont trois valeurs différentes ; `0.0` et `-0.0` aussi
  (sauf en JavaScript, qui n'écrit jamais le signe de zéro). `-0` est l'entier `0`.
- `N` et `K` : au plus 15 chiffres, facultatifs (`[]`, `{}`), vérifiés s'ils sont là. Le crochet, lui, est obligatoire.
- Le rédacteur met les règles devant les colonnes ; le lecteur les accepte dans n'importe quel ordre.
- Le lecteur accepte aussi les valeurs en ligne de la v1 : `[a,b]`, `{nom:valeur}`.
- Une ligne dont le premier caractère est `@` est un en-tête, la racine ou la fin. Toute autre ligne est une ligne de données.
- Plusieurs lignes racine de suite se cumulent ; elles viennent avant tout en-tête. Un rédacteur n'en écrit qu'une.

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

**Objet en colonnes**, `envoi{ville code}` : la case de la ligne donne ses valeurs entre accolades, dans cet ordre, puis
d'autres champs en `nom=valeur`. `-` : l'objet manque ; `null` ; `{}` : l'objet est là, vide. Toute autre valeur est lue
telle quelle.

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
est nommée par son chemin (`@api.routes[2]`), ici comme dans une liste fille. Un document qui n'est ni une table ni un objet avec des champs est une valeur seule :

```amthe2
@= [a 1 null]
```

```json
["a", 1, null]
```

Un élément de liste sans rien à écrire est `.`. Une liste vide est une valeur (`lignes=[]`), pas une table.

**Quelle ligne va où.** Un en-tête sans `^`, ou avec `.` parmi ses parents, commence une section : les tables de la section
d'avant sont fermées, et leurs nombres vérifiés. Le niveau d'une ligne est son nombre d'espaces devant. Niveau 0 : une ligne
de la table qui commence la section. Niveau n : un enfant de la dernière ligne de niveau n − 1, dans la liste fille qui nomme
la table de cette ligne après son `^`. Sous la liste racine sans nom, `@[N]`, une liste fille s'écrit `^@`.

## 5. L'inconnu

Comme en v1, « inconnu » n'est ni `null` ni un champ absent. En JSON : `{"$unknown": {…}}`.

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
3. **Un nombre est cité comme il est écrit** : `1.0` donne `1.0`, pas `1`. Une partie est citée entière, avec son début et
   sa fin.
4. **Seul et nu, `{id}` est la même valeur**, avec son type (`code={id}` : le nombre 7 reste un nombre). Entre
   guillemets, `"{id}"` est son texte. `{key}` seul est un entier si la clé en est un (au plus 15 chiffres, sans zéro
   devant), sinon le texte de la clé.
5. `{{` et `}}` sont des accolades. Un modèle a au plus 8 renvois. `{}` est seul dans sa règle.
6. Les valeurs communes passent en premier, puis les modèles, puis les lignes des listes filles : si une règle a donné une
   valeur au champ d'une liste fille (`lignes=[]`), la première ligne fille la remplace.

## 7. Lecture stricte et lecture tolérante

**Strict** (défaut) : tout écart est une erreur, avec son numéro de ligne. Par exemple : nombre annoncé faux, case
manquante ou en trop, champ écrit deux fois, guillemets ou crochets non fermés, indentation sans parent, règle
impossible.

**La ligne de fin.** Chaque table annonce ses lignes, mais rien n'annonce les tables : coupé juste entre deux tables, un
texte est accepté, et il manque une table. Une dernière ligne `@end` le règle, pour un ou deux tokens :
`encode_tree_v2(data) + "\n@end"`. Le lecteur l'accepte toujours ; avec l'option `end`, il l'exige, et aucune coupure ne
peut alors faire perdre des données en silence. Elle peut redire le nombre de lignes de ses tables, comme en v1 :
`@end commandes=4 lignes=3`. Chaque nombre donné est vérifié ; une table qui n'existe pas en a zéro.

**Tolérant** (`lenient=True`) n'assouplit que ceci, avec un avertissement (sauf pour l'indentation) :

| Écart | Effet |
|---|---|
| nombre de lignes ou de clés faux, dans un en-tête ou après `@end` | lu quand même |
| dernières cases absentes | ces champs manquent |
| `nom=` sans rien après | texte vide |
| largeur d'indentation | acceptée si elle est cohérente |

**Ce que la lecture stricte ne voit pas**, comme un JSON : un caractère changé à l'intérieur d'une valeur. Et, sans
l'option `end`, un texte coupé entre deux tables ou au milieu de sa toute dernière case. Mesuré sans elle sur 143 384
textes abîmés au hasard : 97 % des coupures, 97 % des lignes perdues, 100 % des lignes doublées et 99,9 % des indentations
fausses sont refusées, mais seulement la moitié des caractères changés. Si le texte traverse un endroit peu sûr, signez les
données (section 12).

## 8. Bornes contre les textes piégés

| Borne | Valeur |
|---|---|
| imbrication (valeurs, chemins, lignes) | 100 niveaux |
| chiffres d'un entier | 4 300 (JavaScript : ce qui tient dans un `double`) |
| nombre à virgule ou à exposant | ce qui tient dans un `double` : `1e999` est une erreur |
| ce que les règles peuvent produire | 50 millions de caractères par texte (`max_expanded`) |
| renvois dans un modèle | 8 |

Sans la quatrième borne, une règle d'un Mo et 100 000 lignes courtes produiraient 100 Go. Le compte ajoute 16 par nom
du chemin pour chaque règle examinée, et la taille de la valeur pour chaque règle appliquée.

## 9. Ce que le rédacteur choisit

Le lecteur lit tout, sans réglage. Le rédacteur a trois niveaux, à choisir selon le modèle qui lira.

| Niveau | Ce qu'il écrit | Pour |
|---|---|---|
| `names` | au plus trois cases par ligne (la clé compte), puis chaque champ nommé ; aucune valeur commune dans l'en-tête ; pas de table fille : une liste reste sur la ligne de son parent | les petits modèles : ils perdent le compte des colonnes dans une table large, et le parent d'une ligne fille |
| `columns` (défaut) | toutes les colonnes utiles ; les valeurs communes dans l'en-tête ; une table par liste fille | les autres modèles |
| `max` | plus les parties `{}` | le moins de tokens ; un petit modèle répond parfois le morceau au lieu du texte entier |

Pour chaque champ, le rédacteur compare le coût de chaque écriture (`nom=` sur chaque ligne, colonne, valeur
commune, modèle, partie) avec une estimation de tokens indépendante du modèle visé, et garde la moins chère.
- **Une valeur commune est devant les colonnes, et vraie pour toutes les lignes.** Sur 144 réponses
  (36 questions à quatre petits modèles) : 102 justes quand elle est devant, 91 derrière, 131 si chaque ligne la répète. Le format
  permet des exceptions (`devise=USD` sur une ligne), mais le rédacteur n'en écrit pas : ces modèles répondent alors
  l'exception pour les autres lignes (52 bonnes réponses sur 144, contre 134 quand chaque ligne la porte).
- Un modèle `{id}` doit être vrai sur au moins trois lignes sur quatre ; les autres portent leur valeur. Au niveau `names`,
  une table dont une ligne porte une liste d'objets n'en a pas : chaque ligne dit tout.
- Un objet devient des colonnes s'il est là sur au moins la moitié des lignes, avec presque toujours les mêmes champs.
- Une table dont le nom commence par `end` est écrite entre guillemets (`@"endpoints"[2]`) : coupé là, le texte ne passe
  pas pour complet.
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

**Stabilité.** Ce que veut dire un texte de la v2 ne change plus. Une règle nouvelle demanderait une nouvelle version, avec
une première ligne que celle-ci refuse. Ce que le rédacteur choisit peut changer d'une version du SDK à l'autre : comparez et
signez les données, pas les textes.

L'ordre des champs d'un objet n'est pas garanti, comme en JSON. Celui d'une liste l'est.

## 11. Dans chaque langage

| | Écrire | Lire | Consigne |
|---|---|---|---|
| Python | `encode_tree_v2(data, level="columns")` | `decode_tree_v2(text, lenient=False, warnings=None, end=False)` | `tree_v2_guide(text)` |
| TypeScript | `encodeTreeV2(data, level)` | `decodeTreeV2(text, { lenient, warnings, end })` | `treeV2Guide(text)` |
| Go | `EncodeTreeV2(data, level)` | `DecodeTreeV2(text, TreeV2Options{...})` | `TreeV2Guide(text)` |
| Java | `TreeV2.encode(data, level)` | `TreeV2.decode(text, lenient, warnings[, maxExpanded, end])` | `TreeV2.guide(text)` |
| Rust ([`sdk/rust`](../sdk/rust/README.md)) | `encode(&data, level)`, `encode_json(json, level)` | `decode(text)`, `decode_with(text, options)` | `guide(text)` |
| Terminal | `amthe tree encode --v2 [--level …]` | `amthe tree decode [--end]` | `amthe tree guide --v2` |

## 12. Forme canonique : signer, hacher, comparer

Un même document a beaucoup de textes valides : trois niveaux, et tout autre rédacteur. On ne signe donc **jamais le texte
d'un arbre**, et on ne compare pas deux textes : on signe les données.

1. Lire le texte, en mode strict.
2. Écrire le résultat en JSON canonique, [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) : clés triées par unités UTF-16,
   aucune espace, nombres comme les écrit ECMAScript, UTF-8.
3. Hacher ou signer ces octets.

Un arbre, son JSON et le même arbre à un autre niveau ont alors la même empreinte, dans tous les langages.

| | JSON canonique | SHA-256 |
|---|---|---|
| Python | `amthe_guard.canonical_args(data)` | `amthe_guard.args_sha256(data)` |
| TypeScript | `canonicalArgs(data)` | `argsSha256(data)` |
| Go | `CanonicalArgs(data)` | `ArgsSHA256(data)` |
| Java | `Json.canonicalArgs(data)` | `Json.argsSha256(data)` |
| Rust | `data.canonical()` | avec la bibliothèque de votre choix |
| Terminal | | `amthe tree hash fichier` (un arbre ou du JSON) |

Ce sont les fonctions qui signent déjà les arguments d'une action ([spécification du contrôle](AMTHE_CONTROLE_SPEC_v1.md),
section 7.8). Deux limites viennent de la RFC 8785, où un nombre est un `double` :
- `1` et `1.0` ont la même empreinte, `0.0` et `-0.0` aussi ;
- un nombre au-delà de 2^53 n'a pas de forme canonique : une erreur, jamais une valeur arrondie. Un identifiant de cette
  taille s'écrit comme un texte.

## 13. Conformité

[`conformance/tree_v2`](../conformance/tree_v2/README.md) contient les vecteurs, et un programme qui vérifie une
implémentation dans n'importe quel langage, comme une boîte noire.

- **Lecteur** : il lit chaque texte des vecteurs et trouve les mêmes données, et refuse ceux qui sont refusés.
- **Rédacteur** : un lecteur strict retrouve exactement les mêmes données dans ses textes. Il n'a pas à écrire les textes des
  vecteurs : ce sont les choix de la section 9.
- Une implémentation qui écrit les mêmes textes que les SDK, aux trois niveaux, peut le dire : les vecteurs le vérifient aussi.
