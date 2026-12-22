# Revue d'attaque du 2026-12-22 — horloge manipulée, rejeu partagé entre langues

Ce rapport couvre deux tests qui manquaient au modèle de menaces
(`docs/THREAT_MODEL.md`) :
- **T6, l'horloge** : un garde dont l'horloge avance ou recule ;
- **T4, le rejeu partagé entre langues** : la mémoire anti-rejeu partagée
  entre les gardes de plusieurs langues.

C'est une auto-revue. Elle ne remplace pas un audit externe.

**Cadre.**
- Le travail s'est fait sur une copie locale, avec des clés de test
  (`22…`) et un serveur lancé dans un dossier temporaire.
- La branche est `claude/clock-and-shared-replay`. `main` n'a pas été
  modifié.
- Chaque faille a été reproduite sur `main` (acca227) avant d'être
  corrigée.

## Résumé

| # | Gravité | Statut | Résumé |
|---|---|---|---|
| C1 | moyenne | confirmée (Python, SQLite), corrigée dans les cinq SDK | Après un saut en avant du serveur **et** du garde, le ménage de la mémoire oubliait les jetons exécutés. Un jeton s'exécutait une seconde fois au retour de l'horloge. |
| C2 | moyenne | confirmée (Python), corrigée | Un rejeu refusé laissait la base SQLite verrouillée. Les autres gardes du fichier attendaient 5 s, puis plantaient (`database is locked`). |
| C3 | — | limite, documentée et testée | Un garde hors ligne neuf, sans mémoire, dont l'horloge recule, accepte un jeton expiré qu'il n'a jamais vu. |

Ce qui tenait déjà, et qui est maintenant testé dans les cinq SDK :
- horloge en avance : `expired` ;
- horloge en retard au-delà de `skew` : `not_yet_valid` ;
- un jeton déjà exécuté reste refusé quand l'horloge recule.

## C1 — Le ménage après un saut d'horloge rouvrait un jeton exécuté

**Attaque** (journal conservé hors dépôt, `clock_before_fix.txt`) :
1. Un garde Python avec `AMTHE_REPLAY_DB` exécute le jeton A à t = 1010.
2. Le serveur et le garde sont poussés deux jours en avant. Le serveur
   signe là-bas un jeton B. Le garde l'exécute, et fait au passage le
   ménage de sa mémoire, qui efface A.
3. Les horloges reviennent à t = 1020. A est de nouveau dans sa fenêtre de
   validité, et le garde l'exécute une **seconde fois**.

Sortie sur acca227, chaque étape étant un processus neuf :

```
1. jeton A a t=1010 (processus 1): EXECUTE
2. serveur et garde a t+2j : jeton B (processus 2, menage): EXECUTE
3. retour a t=1020 : jeton A rejoue (processus 3): EXECUTE
```

**Condition :** il faut déplacer l'horloge du serveur aussi, pour qu'il
signe un jeton valide dans le futur. Si seule l'horloge du garde saute, tous
les jetons y sont expirés : il ne fait aucun ménage, et rien ne passe (cas 1
de la sonde, refusé).

**Pour les autres SDK :**
- Rust utilise le même ménage SQLite. Le cas est le même par construction,
  mais il n'a pas été rejoué avant la correction.
- TypeScript, Go et Java ne font le ménage du répertoire qu'une fois toutes
  les 1024 exécutions. Le même cas y est possible, mais n'a pas été démontré
  : c'est une hypothèse.

**Correction, dans les cinq SDK.** Le garde retient l'heure la plus récente
à laquelle il a accepté un jeton :
- en mémoire ;
- avec la mémoire anti-rejeu : la table `guard_clock` du fichier SQLite
  (Python, Rust), ou le fichier `clock` du répertoire (TypeScript, Go,
  Java).

Une horloge revenue plus loin en arrière que `skew` est refusée avec le
verdict `clock_went_back`. En SQLite, la lecture, le ménage et
l'inscription se font dans une seule transaction `BEGIN IMMEDIATE`. Dans le
répertoire, le fichier `clock` est réécrit en entier (écriture puis
renommage), et un fichier illisible ferme le garde
(`replay_store_unavailable`).

Effet secondaire utile : une fois que la mémoire a vu une heure récente,
reculer l'horloge pour exécuter un vieux jeton capturé est refusé aussi.

**Reprise après un vrai incident d'horloge :**
1. Remettre l'horloge à l'heure.
2. Attendre l'expiration des jetons (60 s par défaut).
3. Supprimer le fichier `clock` ou la ligne `guard_clock`.

## C2 — Un rejeu refusé bloquait la base partagée

Quand le `INSERT` échouait (jeton déjà utilisé), le `DELETE` du ménage
gardait sa transaction ouverte, et donc le verrou d'écriture. Mesuré sur
acca227 :
- **Un seul rejeu bloque les autres.** Un autre garde du même fichier
  attend 5 s, puis lève `sqlite3.OperationalError: database is locked`. Ce
  n'est pas un refus propre, c'est une exception.
- **Gardes concurrents.** 8 gardes lancés en même temps sur le même jeton
  donnent 1 `ok`, 1 `already_used` et 5 exceptions `database is locked`.
  Un huitième fil n'a rendu aucun verdict : son exception est survenue dès
  l'ouverture du garde.

Un attaquant qui rejoue une seule fois un jeton capturé bloque donc toutes
les copies du service qui partagent le fichier. L'action n'est jamais
exécutée, mais le service tombe en panne.

**Correction.**
- `rollback` après le refus.
- Toute erreur SQLite est rendue comme `replay_store_unavailable`, un
  refus propre.

Rust n'avait pas ce défaut : chaque instruction y est validée seule.

## C3 — Limite : garde neuf, sans mémoire, horloge reculée

Rien dans un garde hors ligne neuf ne connaît l'heure réelle. S'il n'a pas
de mémoire anti-rejeu et que son horloge recule, il accepte un jeton expiré
jamais utilisé. Ce cas est testé pour rester visible. Deux choses le
ferment :
- le garde en ligne, testé contre le vrai serveur : le jeton expiré est
  refusé, quelle que soit l'horloge du garde ;
- une mémoire anti-rejeu qui a vu une heure plus récente (`clock_went_back`).

## Rejeu partagé entre langues

`sdk/python/test_replay_cross_language.py` lance un vrai processus par
langue (`tests/cross_replay/`) :
- TypeScript, Go et Java sur un même répertoire ;
- Python et Rust sur un même fichier SQLite.

Résultats :

| Cas | Résultat |
|---|---|
| Un jeton exécuté dans une langue, présenté dans chacune des autres | `already_used` partout |
| Même nom de fichier d'étape, même contenu, même fichier `clock`, dans les trois langues | identiques |
| Course : 12 processus (4 TypeScript, 4 Go, 4 Java) sur un même jeton | 1 `ok`, 11 `already_used` |
| Course : 8 processus (4 Python, 4 Rust) sur un même jeton | 1 `ok`, 7 `already_used` |
| Jeton redélivré pour une étape exécutée en Java | refusé en TypeScript et en Go, accepté après `forget` en TypeScript |
| Horloge renvoyée en arrière après une exécution dans une autre langue | `clock_went_back`, en répertoire et en SQLite |
| Fichier `clock` illisible | `replay_store_unavailable` dans les trois langues |

Sur acca227, 4 de ces 9 tests échouaient. Ils portaient sur `clock` et
`clock_went_back`, qui n'existaient pas. Les tests sans horloge passaient
déjà.

## Rejouer

```bash
cargo build --bin amthe_parser
(cd sdk/typescript && npx tsc -p tsconfig.json) && (cd sdk/java && mvn -q compile)
python3 -m pytest -q sdk/python/test_guard_clock.py sdk/python/test_replay_cross_language.py
(cd sdk/typescript && npm test) ; (cd sdk/go && go test -run ManipulatedClock .)
(cd sdk/java && mvn -q test -Dtest=GuardClockTest)
cargo test --lib a_manipulated_clock
```

## Horloge qui saute pendant une exécution

Testé le même jour en Python (en mémoire et SQLite) et en TypeScript (en
mémoire et répertoire). L'horloge change entre la vérification du jeton et
son inscription, de trois façons :
- deux jours en arrière ;
- deux jours en avant ;
- un aller-retour.

Le jeton est présenté trois fois, puis trois fois à un autre garde sur la
même mémoire. Il ne s'exécute jamais plus d'une fois.

## Non fait

- ~~Ce même test en Go, en Java et en Rust.~~ Fait le même jour
  (`guard_clock_test.go`, `GuardClockTest.java`, `src/server/guard.rs`) :
  aucun jeton exécuté deux fois.
- Un répertoire anti-rejeu sur un système de fichiers réseau (NFS) : la
  création exclusive et le renommage atomique y dépendent du montage.
