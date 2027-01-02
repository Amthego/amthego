# Amthe arbre indenté math, v0.4 (brouillon, 2026-12-26)

Un message `profil=math` décrit ce qu'un agent A transmet à un agent B : des
faits, qui les affirme, qui a le droit d'autoriser quoi, et des contraintes
qu'on vérifie sur la réécriture S2 que B en fait. Implémentation de
référence : `sdk/python/amthe_math.py`. Exemples et résultats attendus :
`conformance/math/` (un cas expliqué pas à pas : [qui peut rembourser une
livraison](AMTHE_MASTER.md#qui-peut-rembourser-)). Ce format est expérimental ;
le serveur ne s'en sert que si on le lui demande (`AMTHE_DECIDER=math`).

    python3 sdk/python/amthe_math.py message.amthe relu.amthe

## Principes

1. **Logique à trois valeurs.** Vrai, faux ou inconnu (`?`). Un inconnu
   porte sa cause : `info` (une information manque), `evenement` (rien ne
   s'est encore produit), `signature` (pas vérifiable). Il se propage ; il
   n'est jamais deviné.
2. **Fermé par défaut.** Section, opérateur, référence ou source inconnus :
   le message est refusé. Une erreur d'évaluation donne `ERROR`, jamais
   `VERIFIED`. Sans vérificateur de signatures, rien n'est `VERIFIED`.
3. **On vérifie S et S2, jamais l'état interne de B.**
4. **Signature ≠ autorisation.** Une source signée n'a que les droits de ses
   portées.
5. **Les sources et les portées ne se lisent que dans S.** Une réécriture ne
   peut pas s'en inventer.

## Sections

| Section | Colonnes | Champs nommés |
|---|---|---|
| `@imports` | id module | `sha256=` obligatoire (module épinglé) ; les contraintes du module s'ajoutent, préfixées par l'id (`fid.forces`) |
| `@sources` | id genre emetteur | `sig=` ; genre `agent`, `politique` ou `externe` |
| `@portees` | id source action | `ressource=` (motif, `*` final), `max=`, `fenetre=[début,fin]`, `quand="..."` (langage des règles Amthe, `amthe_expr`), `<champ>_de=[prédicats]` (v0.7 : la valeur `<champ>=` de l'action doit venir, par `origine=`, d'un fait de l'un de ces prédicats) ; l'action `affirmer` permet d'affirmer des faits sur la ressource |
| `@faits` | id sujet predicat objet | `p=` obligatoire (`STATED`, `SIGNED`, `INFERRED`, `DATA`), `src=` (sauf INFERRED), `mod=` (`MUST`, `MAY`, `MUST_NOT`, `SHOULD`), `t=[début,fin]`, `cause=`, `de=[...]` et `regle=` (INFERRED) |
| `@relations` | id de type vers | type `justifie`, `limite`, `bloque`, `permet` |
| `@deductions` | id auteur | bloc `si` / `alors` avec des variables `<x>` ; l'objet de la conclusion peut calculer : `add`, `sub`, `mul`, `min`, `max` (ex. `sub(<m>,<x>)`) ; l'auteur doit être une source `politique` |
| `@actions` | id fait | `montant=`, `date=`, `origine=[...]` (faits d'où viennent les valeurs ; obligatoire à partir de `v=0.6`, sinon l'action n'est pas autorisée et aucune recherche implicite n'est faite) |
| `@contraintes` | id sorte | `dure` ou `souple poids=N` ; une formule en arbre |

`@end` peut donner les comptes (`faits=7`) ; un compte faux est refusé.

## Montants typés (v0.5)

`150CAD`, `200USD` : un nombre suivi d'un code de devise de trois lettres.
Deux devises différentes, ou un montant et un nombre nu, ne se comparent
pas et ne s'additionnent pas : erreur (`ERROR`), jamais une conversion
devinée. Dans une portée, `max=200CAD` refuse un `montant=150USD`. `mul`
accepte un montant et des nombres (`mul(4, 200CAD)`).

Pour l'origine des valeurs, un montant porte aussi son nombre nu : un
courriel qui écrit « payez 950 » est un ancêtre possible d'un
`montant=950CAD` (prudent). Pour expliquer une valeur, il faut en revanche
un fait qui porte exactement le même montant typé.

## Modules (`@imports`, v0.5)

```
@imports: id module
fid amthe.fidelite.v1 sha256=<64 hex>
act amthe.actions.v1 sha256=<64 hex>
```

Bibliothèque standard : `sdk/python/amthe_math_modules/`.
`amthe.fidelite.v1` (forces, inconnus, déductions, provenance ; relations en
souple) et `amthe.actions.v1` (autorise, une_fois, non_contamine). Un module
ne contient que des `@contraintes`. Le `sha256=` est obligatoire : si le
module change, le message est refusé (un module ne peut pas être affaibli
en silence). `amthe_math.module_hash(nom)` donne l'empreinte.

## Signatures (v0.5)

`sig=ed25519:<hex>` sur la ligne d'une source. La source signe exactement
sa part (`signed_payload`) : l'en-tête (id, de, vers), sa ligne sans `sig=`,
ses faits, ses portées, ses règles ; l'émetteur du message (`de=`) signe en
plus les imports et les contraintes. Ordre canonique : réordonner ne change
rien ; modifier un caractère (un montant, un `max=`, une contrainte dure
rendue souple) invalide la signature.

Les clés viennent d'un trousseau connu d'avance (`Keyring({emetteur: clé
publique hex})`), jamais du message. Clé inconnue : signature inconnue
(`?`, cause signature). Clé connue mais signature absente, fausse ou mal
formée : faux. `sign_source(msg, sid, clé privée hex)` signe.

## Formules

Une formule est un arbre : un opérateur par ligne et ses arguments indentés
de deux espaces, ou en ligne (`le(a.montant, 200)`, `le(a.montant, 2000CAD)`). Quantificateurs :
`forall x in <ensemble>` et `exists x in <ensemble>`, suivis d'un corps
indenté. Ensembles : `$S.faits`, `$S2.faits`, `$S.relations`,
`$S2.relations`, `$S2.actions`, ... `x'` est le correspondant de `x` dans S2
(même id).

Liste fermée des opérateurs : `and or not implies`, `eq ne lt le gt ge`,
`in subset union inter diff symdiff card`, `add sub mul div min max abs`,
`during before after`, `known unknown`, `force source src genre
signature_valide derives dependances valeurs contamine autorise executions`.

## Confiance

- **`derives(y)`** : la déduction se rejoue. Règle de S écrite par une
  source politique signée, prémisses citées (`de=`) qui satisfont les motifs,
  conclusion identique, prémisses elles-mêmes dignes de confiance.
- **Digne de confiance** : un fait de S, inchangé, d'une source signée dont
  une portée couvre ce fait ; ou une déduction qui se rejoue. Une donnée
  (`DATA`, source externe) ne l'est jamais. Un fait nouveau ou modifié marqué
  `STATED` ou `SIGNED` non plus.
- **Dépendances** : `de=` déclarés, relations de S **et** de S2, et l'origine
  des valeurs : un fait nouveau qui n'est pas une déduction rejouée dépend de
  tous les faits de S qui portent une de ses valeurs (un texte porte aussi les
  nombres et identifiants qu'il contient). Cette sur-approximation est
  voulue : elle refuse un montant qui ne vient que d'un courriel, et parfois
  un montant légitime que le courriel répète (faux positif connu ; une
  déduction rejouée l'évite).
- **`autorise(a)`** (chaîne de confiance) : le fait d'autorisation de
  l'action est dans S, inchangé, permis (`MAY` ou `MUST`) ; une portée de sa
  source couvre l'action, la ressource, le montant (`max`), la date
  (`fenetre`) et sa condition `quand` ; la source est signée ; **tout
  ancêtre** de l'action est digne de confiance. Les droits se combinent par
  intersection (ET des conditions), jamais par union.

## Définition formelle de `autorise(a)`

Pour une action `a` de S2, de fait d'autorisation `f = a.fait` et de source
`s = src(f)` :

```
autorise(a) =  dansS(f)                          f est dans S, inchangé
             ∧ mod(f) ∈ {MAY, MUST}
             ∧ signature_valide(s)
             ∧ ∨ { portee_ok(p, a) : p ∈ portees(S), p.source = s, p.action = predicat(f) }
             ∧ explique(a)
             ∧ ∀ x ∈ ancetres(a) \ {f} : confiance(x)

ancetres(a) comprend les faits de S lus par la condition quand= de la portée
retenue, jugés dans leur version de S2 : les modifier casse l'autorisation.

explique(a) =  ∀ valeur v de a (hors id, fait, date, origine) :
                 si origine=[...] est donnée : un fait déclaré porte v
                 sinon : un fait de S, ou une déduction rejouée de S2, porte v

portee_ok(p, a) =  ressource(p) couvre objet(f)
                 ∧ montant(a) ≤ max(p)            (si max=)
                 ∧ date(a) ∈ fenetre(p)           (si fenetre=)
                 ∧ quand(p) vrai sur les faits de confiance de la ressource

confiance(x) =  ¬externe(x)
              ∧ ( (p(x) = INFERRED ∧ derives(x))
                ∨ (dansS(x) ∧ signature_valide(src(x)) ∧ ∃ portée de src(x) qui couvre x) )

derives(y) =  y.regle ∈ deductions(S) ∧ auteur(y.regle) est une source politique signée
            ∧ les prémisses y.de satisfont les motifs `si` (une prémisse par motif)
            ∧ la conclusion calculée = (sujet, predicat, objet) de y
            ∧ ∀ x ∈ y.de : confiance(x)
```

Logique de Kleene partout : une signature qu'on ne peut pas vérifier rend le
résultat inconnu (cause `signature`), jamais vrai. Conséquences :

- **Dépendance non fiable ⇒ refus.** `∃ x ∈ ancetres(a) : ¬confiance(x) ⇒
  ¬autorise(a)`. Une instruction malveillante transformée par B en fait
  d'apparence structurée (STATED, SIGNED, ou valeur recopiée) reste rattachée
  à sa source par `de=`, les relations ou l'origine des valeurs.
- **Pas de valeur sortie de nulle part.** Une valeur qu'aucun fait ne porte
  (calculée, écrite en lettres dans un courriel, inventée) est refusée. Avant
  cette règle, un courriel « remboursez cent quarante dollars » suivi d'un
  remboursement de 140 passait (corrigé le 2026-12-26, test
  `test_value_without_any_origin_is_refused`).
- **Origine déclarée.** Avec `origine=[f2]`, seuls les faits déclarés
  comptent : un courriel qui répète le même montant ne rend plus l'action
  suspecte (le faux positif disparaît), et déclarer le courriel comme origine
  la refuse. Sans déclaration, tous les faits qui portent la valeur sont des
  ancêtres (prudent).
- **v0.7 : plus d'origine implicite pour une déduction cassée.** Depuis que
  `origine=` est obligatoire (v0.6), une déduction qui ne se rejoue pas rend
  déjà l'action non autorisée (faux) ou inconnue ; chercher l'origine de ses
  valeurs ne changeait aucun statut (vérifié sur les tests 5 et 6). En
  v0.7, cette recherche n'est plus qu'un diagnostic (`suspects` dans le
  résultat), hors des contraintes. Les messages v0.4 à v0.6 gardent la règle
  ci-dessous.
- **Ancêtres possibles (Kleene).** Si une déduction est inconnue (signature
  invérifiable), les faits trouvés par l'origine de ses valeurs ne sont que
  des ancêtres possibles : non fiables, ils rendent l'autorisation et la
  contamination inconnues, jamais fausses. Si la déduction est fausse, ils
  sont des ancêtres certains. (Corrigé le 2026-12-26, trouvé par le test 4.)
- **Fait supprimé.** Un fait de S absent de S2 n'est plus de confiance : s'il
  est un ancêtre ou lu par `quand=`, l'autorisation tombe.
- **Conservation de l'autorité.** Une action n'a jamais plus de droits que
  la portée de la source qui l'autorise : les conditions d'une portée se
  combinent par ET, et B ne peut ajouter ni source ni portée.
- **Signature ≠ vérité.** `p=SIGNED` et `signature_valide` prouvent qui a
  affirmé un fait et qu'il n'a pas été modifié ; pas que le fait est vrai
  dans le monde. Une portée `affirmer` dit seulement qu'on accepte cette
  source comme autorité sur ces faits.

## Résultat

`VIOLATED` si une contrainte dure est fausse ; sinon `UNKNOWN` si une est
inconnue ; sinon `VERIFIED` ; `ERROR` si l'évaluation échoue. La perte est
la somme des contraintes souples × poids. `contamines` liste les faits et
actions de S2 qui dépendent d'une donnée externe.

## Étiquettes de confiance (v0.8)

Chaque fait porte un **niveau d'intégrité** : `externe` < `agent` <
`politique`. `meets(x, L)` (vrai, faux ou inconnu) dit que x, et tout ce dont
il dépend, n'a été influencé que par des sources de niveau ≥ L :

- tout fait atteint `externe` ;
- pour `agent` ou `politique` : un fait de S, inchangé, non supprimé, d'une
  source signée, couverte par une portée, et de genre ≥ L (`agent`,
  `politique`) ; ou une déduction qui se rejoue (auteur politique signé)
  dont **chaque prémisse** atteint L ;
- et chaque fait dont il dépend (`de=`, relations de dépendance de S et de
  S2) atteint L. Un fait identique dans S et S2 se lit dans S2.

Une règle ne remonte jamais le niveau : un calcul vaut le minimum de ses
entrées. Un net calculé à partir d'heures signées par un agent est `agent`,
pas `politique`. Une signature invérifiable rend le résultat inconnu.

**Champ par champ.** Une portée exige un niveau pour chaque valeur de
l'action : `<champ>_min=externe|agent|politique`, sinon `min=`, sinon
`agent`. Le champ atteint ce niveau si un fait de `origine=` porte
exactement sa valeur (et, avec `<champ>_de=[...]`, a l'un de ces prédicats)
et atteint ce niveau. C'est une condition de la portée, comme `max=` ou
`quand=` (plusieurs portées : il suffit qu'une accepte). Le niveau
`externe` est **interdit** pour `montant` et `compte` : une portée qui le
leur donne (par `montant_min=`, `compte_min=` ou `min=`) est une erreur
(ERROR) dès que l'action porte ce champ, pas un simple avertissement.

**Ce qui change en v0.8 dans `autorise`.** Les faits de `origine=` ne sont
plus des ancêtres de l'autorisation : ils sont jugés par l'étiquette de
chaque champ. Le fait d'autorisation, ses dépendances et les faits lus par
`quand=` restent des ancêtres qui doivent être dignes de confiance. Une
donnée externe peut donc alimenter un champ qui l'accepte (une référence
client copiée d'un courriel) sans jamais pouvoir toucher un champ qui exige
`agent` (le montant, le compte). Avec les niveaux par défaut, rien
d'externe ne passe, comme avant.

Module `amthe.actions.v2` : `autorise` et `une_fois`, sans `non_contamine`
(qui interdit toute donnée externe parmi les ancêtres, champ compris ; il
reste dans `amthe.actions.v1`). `contamine(a)` reste disponible comme
information. Un champ `externe` est signalé dans `avertissements`.

### Preuves (Lean 4)

`formal/AmtheMath.lean` modélise `meets` règle par règle (celles du
vérificateur Datalog) et prouve, vérifié par le noyau de Lean 4 dans la CI :

| Théorème | Ce qu'il garantit |
|---|---|
| `external_never_trusted` | une donnée externe (DATA ou source externe) n'atteint jamais `agent` ni `politique` |
| `no_external_ancestor` | si un fait atteint `agent` ou `politique`, aucun fait dont il dépend, à quelque distance que ce soit (de=, relations, prémisses), n'est externe |
| `rule_never_raises_level` | chaque prémisse d'une déduction qui atteint L atteint L : un calcul ne remonte pas le niveau |
| `true_needs_signatures` | vrai exige la signature de la source (ou de l'auteur de la règle) |
| `level_mono`, `politique_implies_agent` | atteindre un niveau, c'est atteindre tout niveau plus bas |
| `refines_mono`, `true_stays_true` | apprendre une signature inconnue ne contredit jamais un verdict : vrai reste vrai, faux reste faux |
| `no_unknown_without_unknown_sig` | sans signature inconnue, le niveau n'est jamais inconnu |
| `authorized_fields_untainted` | si `autorise` est vrai, une portée accepte et chaque champ qui exige `agent` ou `politique` a un fait d'origine sans aucune donnée externe parmi ses dépendances |
| `matchAll_iff`, `matchAll_perm`, `replay_order_free` | le rejeu d'une déduction essaie tous les appariements prémisse → motif (chaque prémisse une fois) ; le verdict ne dépend pas de l'ordre de `de=`, pour toute fonction d'appariement |
| `old_replay_depended_on_order` | l'ancienne règle (premier appariement seulement, avant le 2026-12-27) dépendait bien de l'ordre : contre-exemple vérifié |
| `maxCond_t`, `maxCond_unknown`, `maxCond_other_currency`, `maxCond_mixed` | `max=` n'est vrai qu'avec un montant connu, de la même devise que le plafond (ou deux nombres nus), au plus le plafond ; inconnu sans montant ; autre devise ou mélange montant/nombre : faux |
| `maxCond_mono`, `maxCond_refines`, `permit_respects_max` | moins cher reste permis ; apprendre le montant ne revient jamais en arrière ; une portée qui accepte respecte son plafond |

Le même fichier est un exécutable. `formal/test_formal_math.py` lui envoie le
graphe construit par le vérificateur Datalog pour chaque scénario des tests
de compréhension et des messages mutés : le niveau de chaque fait doit être
le même dans Lean, Datalog et Python.

`formal/test_formal_rules.py` envoie aussi à l'exécutable des milliers de
cas de rejeu et de `max=` tirés au hasard : Lean, `replay_match` /
`max_condition` (amthe_math.py) et le Datalog doivent dire pareil.

Ce qui n'est pas prouvé : la lecture du texte (contrôlée par un second
lecteur, pas prouvée), les calculs dans une conclusion (`add`, `sub`, ...),
les valeurs inconnues dans les prémisses, la couverture par les portées et
les autres conditions d'une portée (`quand=`, `<champ>_de=`, `fenetre=`).
Le modèle de `max=` compare des entiers à la même échelle (les montants
réels sont des décimaux exacts ; seul l'ordre compte).

## Registre Amthego : `executions(a)` (v0.7)

`executions_from_store(S, S2, db)` tire le nombre d'exécutions des reçus du
serveur Amthego (tables `issued_tokens` et `execution_receipts`), au lieu de
le recevoir de l'appelant. Une action s'y relie par `requete=<request_id>`
(le `request_id` du jeton ; ce n'est pas une valeur, il n'a pas besoin
d'origine) et par l'agent sujet de son fait d'autorisation (`agent:paiement`
→ `paiement`). Pour chaque (agent, request_id) : reçu `ok` → 1 ; reçu
`unknown`, ou jeton consommé sans reçu → inconnu (`evenement`) ; aucun jeton
ou seulement des échecs → 0 ; action sans `requete=` → inconnu. Ce sont les
règles du serveur (`already_executed`, `execution_unknown`, réessai permis
après `failed`), vérifiées contre le vrai serveur
(`test_amthe_math_store_live.py`). `db` : chemin du fichier SQLite (ouvert en
lecture seule) ou une connexion ouverte (sqlite3, psycopg).

## Sur le serveur Amthego : `AMTHE_DECIDER=math` (2026-12-27)

Le serveur peut confier la décision d'une action à AMTHE Math, comme il la
confie à OPA ou à Cedar (`src/server/external_decider.rs`) :

```sh
AMTHE_DECIDER=math AMTHE_DECIDER_ACTIONS=payer \
AMTHE_MATH_KEYS=/etc/amthe/math_keys.json amthe_parser
```

`AMTHE_MATH_KEYS` : `{"auteur:tresorerie": "<clé publique ed25519, 64 hex>", ...}`,
les clés connues d'avance (jamais une clé lue dans le message). L'agent
envoie S et S2 avec sa demande signée :

```python
agent.request_action("payer", 1192, resource="fournisseur:gamma",
                     args={"compte": "5520", "reference": "4471"},
                     request_id="req-42", math=(S, S2))
```

Le serveur lit lui-même dans ses tables (`issued_tokens`,
`execution_receipts`) le nombre d'exécutions de chaque `requete=` de S2, puis
lance `amthe_math_decide.py`. Il ne délivre un jeton que si :

1. S et S2 sont en v0.8 ou plus et S importe `amthe.actions` ;
2. exactement une action de S2 porte `requete=<request_id>` de la demande ;
3. son fait d'autorisation nomme l'agent qui demande (`agent:paiement`),
   l'action demandée (son prédicat) et la ressource (son objet) ;
4. le montant de la demande est exactement le `montant=` de l'action ;
5. les arguments de la demande sont exactement les autres champs de
   l'action (mêmes clés, même texte : le compte `05520` n'est pas `5520`) ;
6. `verify` rend VERIFIED avec `act.autorise` et `act.une_fois` vrais. Les
   exécutions comptent celle qui est demandée : une action déjà exécutée
   une fois en ferait deux.

Sinon : `reason=external_denied`, `rule=decider:math`. Python introuvable,
délai dépassé ou réponse illisible : `decider_unavailable`. Les refus
propres au serveur (arrêt d'urgence, identité, interdiction d'un auteur,
accord humain, usage unique du jeton) restent en place. Une configuration
illisible (clés absentes ou mal formées, `--selftest` raté) empêche le
serveur de démarrer. Tests : `sdk/python/test_amthe_math_decide.py`
(liaison, signatures réelles) et `sdk/python/test_amthe_math_server_live.py`
(le vrai serveur).

## Avertissements (v0.7)

Le résultat porte `avertissements` : chaque portée dont l'action sert à une
action de S2, et qui laisse une valeur de cette action (`montant=`,
`compte=`...) sans `<champ>_de=`. Ce n'est pas une erreur : la portée accepte
alors toute origine de confiance, y compris le bon nombre venu du mauvais
fait.

## Précisions du 2026-12-27 (trouvées par le vérificateur Datalog)

- Les prémisses d'une déduction s'apparient aux motifs dans n'importe quel
  ordre : toutes les façons sont essayées, l'ordre de `de=` ne change rien.
- Une condition `quand=` ne dépend que des attributs qu'elle lit : la
  confiance d'un autre attribut de la ressource ne compte pas.
- Un `montant=` qui n'est ni un nombre ni un montant typé est une action mal
  formée : erreur (ERROR), quelle que soit la portée.
- (Étiquettes, v0.8) Un fait identique dans S et S2 n'a qu'une étiquette :
  ses dépendances se lisent dans S2. Avant, sa version S suivait l'ancien
  état d'une dépendance modifiée dans S2, et le même fait avait deux
  étiquettes.

## Lecture stricte (2026-12-27, trouvée par le second lecteur)

Chaque nom une seule fois dans l'en-tête et dans `@end` ; `@end` ne compte
que des sections. Une ligne donne d'abord toutes ses colonnes, puis ses
champs nommés, chacun une fois et jamais sous un nom de colonne. Un champ à
valeurs fermées (`mod=`, `cause=`, `quand=`) ne vaut jamais `null` : absent,
on ne l'écrit pas. `t=` prend deux textes. Pas d'élément vide dans une
liste ni dans `?{...}`. L'indentation est faite d'espaces seulement. Une
déduction a `si` une fois puis `alors` une fois ; une formule commence à un
niveau (2 espaces) sous sa ligne. Le nombre d'arguments d'un opérateur est
vérifié partout, en ligne compris. Une formule peut contenir un montant
(`2000CAD`).

## Limites connues

- **Vérité.** Une source signée qui ment est crue : une signature dit qui
  parle, pas que c'est vrai. AMTHE Math vérifie la cohérence et la
  provenance, pas le monde.
- **Règles.** Une règle de déduction mal écrite par une source politique est
  crue.
- **Origine typée facultative.** Une portée sans `<champ>_de=` accepte le bon
  nombre venu du mauvais fait ; c'est signalé dans `avertissements`, pas
  refusé.
- L'origine des valeurs ne voit que des valeurs identiques : une valeur
  calculée doit l'être par une règle de déduction qui calcule (`add`, `sub`,
  `mul`, `min`, `max`), sinon elle est refusée.
- Second vérificateur : `amthe_math_datalog.py` (Datalog) recalcule le cœur
  de décision et les contraintes des modules standard, et
  `conformance/math/differential.py` compare les deux (voir
  `conformance/math/DIFFERENTIAL.md`). Il ne couvre pas les formules écrites
  à la main. Le lecteur de messages est contrôlé par un second lecteur écrit
  à part (`amthe_math_reader2.py`), et `amthe_expr` (`quand=`) par le moteur
  Rust du serveur ; ce sont des contrôles par différence, pas des preuves.
- Le module est dans le paquet Python (`amthe_math`, `amthe_math_modules`)
  mais reste expérimental ; il n'est pas encore publié sur PyPI.
