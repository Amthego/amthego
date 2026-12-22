# Revue d'attaque du 2026-12-22 — garde en ligne face à un serveur hostile

Le garde en ligne demande au serveur, avant d'exécuter, si le jeton vaut
encore, et le consomme (`token_status`, `consume=true`). Cette revue attaque
ce dialogue du côté du garde, avec un faux serveur, ou un intermédiaire qui
se fait passer pour lui :
- il ne connaît pas la clé du serveur ;
- il peut répondre ce qu'il veut, aussi lentement et aussi longuement qu'il
  veut.

C'est une auto-revue. Elle ne remplace pas un audit externe.

**Cadre.**
- Le travail s'est fait sur une copie locale. Les faux serveurs écoutent sur
  127.0.0.1, avec des clés de test.
- La branche est `claude/online-redteam-ci`. `main` n'a pas été modifié.
- Chaque faille a été reproduite sur `main` (fc9443d) avant d'être corrigée.

## Résumé

| # | Gravité | Statut | SDK | Résumé |
|---|---|---|---|---|
| O1 | moyenne | confirmée, corrigée | Python, TypeScript, Java, Rust | Un faux serveur qui envoie un octet toutes les 100 ms bloquait le garde **sans fin**, malgré son délai : le délai valait pour chaque lecture, pas pour l'échange. |
| O2 | moyenne | confirmée, corrigée | Go, Java, TypeScript, Python | Un faux serveur qui envoie un flot continu sans marqueur de fin faisait grossir la mémoire du garde, ou le faisait tourner à 100 % du processeur : jusqu'au délai en Go, sans fin en TypeScript, Python et Java. |

**Aucune de ces failles n'autorise une action.** Le garde attend, puis
refuse (`status_unavailable`), ou reste bloqué. C'est un déni de service :
une requête qui attend le garde ne finit jamais.

Ce qui tenait déjà, et qui est maintenant testé dans les cinq SDK avec le
même faux serveur. Chacun de ces cas donne `status_unavailable` :

| Réponse du faux serveur |
|---|
| signée avec une autre clé |
| autre nonce (rejeu d'une vieille réponse) |
| autre jeton (`audit_hash`) |
| autre `purpose` |
| statut inconnu (`approved`) |
| `consume=true` retiré de la réponse signée |
| réponse sans signature qui recopie la requête |
| réponse coupée avant `---END---` |

## O1 — Un octet à la fois bloquait le garde sans fin

Chaque SDK donnait son délai au socket, à chaque lecture. Un serveur qui
envoie un octet toutes les 100 ms ne le déclenche jamais.

Mesuré sur fc9443d, avec un délai demandé de 2 s (journal
`online_py_ts_before.txt`, conservé hors dépôt) :

| SDK | Résultat |
|---|---|
| Python | aucun verdict, tué après 40 s ; le test seul échoue après 60 s, quand le faux serveur s'arrête de lui-même |
| TypeScript | aucun verdict, tué après 40 s (`setTimeout` de Node est un délai d'inactivité) |
| Java | test toujours bloqué après 815 s, tué à 900 s ; la pile montre le fil principal dans `Agent.sendRaw` |
| Rust | test toujours bloqué, tué à 600 s |

Go tenait déjà : il applique `SetDeadline` une seule fois, pour tout
l'échange.

## O2 — Un flot continu, sans fin de réponse

Le faux serveur envoie des blocs de 64 Kio, sans `---END---`. Mesuré sur
fc9443d :

| SDK | Résultat |
|---|---|
| Go | délai de 10 s : 385 Mo alloués, refus seulement au bout des 10 s (aucune limite de taille, et chaque bloc relisait tout le tampon) |
| TypeScript | aucun verdict, tué après 40 s ; 188 Mo à 5 s, 340 Mo à 15 s, 100 % du processeur |
| Python | aucun verdict, tué après 40 s ; 100 % du processeur (le tampon entier était relu à chaque bloc) |
| Java | bloqué sans fin, comme pour O1 ; chaque bloc décodait tout le tampon en texte |

Rust tenait sur ce point : il limitait déjà la réponse à 1 Mio.

## Correction, dans les cinq SDK

1. **Délai global.** Le délai du garde borne l'échange entier, connexion
   comprise. Avant chaque lecture, le délai restant est recalculé.
2. **Taille bornée.** Une réponse de statut fait quelques centaines
   d'octets. Le garde refuse au-delà de 64 Kio.
3. **Recherche incrémentale du marqueur.** Seuls les nouveaux octets, plus
   les 8 qui les précèdent, sont examinés.

Sur la branche, avec la même inondation et un délai de 10 s, Go refuse en
1 ms avec 1 Mo alloué. Les douze cas passent en 2 à 4 s par SDK, les deux
cas lents compris.

Les fonctions d'envoi générales de Go et de Java (`SendRaw`, `sendRaw`),
utilisées par les agents, ont reçu les mêmes corrections, avec une limite de
32 Mio : un arbre ou un historique peut être long. En Java, le délai y borne
désormais l'échange entier. Le garde Java a une option
`onlineTimeoutMs`.

## Comparaisons entre SDK dans la CI

Le point 2 de la liste vers 99 %. Deux étapes s'ajoutent à
`.github/workflows/ci.yml` :

- **Rejeu partagé entre langues**, en mode strict (`AMTHE_CROSS_STRICT=1`) :
  une langue absente fait échouer la CI au lieu de sauter le test.
- **Test différentiel des lecteurs**
  (`tests/differential/run.sh`) :
  - avec la graine fixe 20261222 ;
  - puis avec une nouvelle graine aléatoire à chaque exécution. Elle est
    affichée dans le journal de la CI, pour rejouer un écart.

Localement, sur la branche, la graine fixe et la graine 1911528954 donnent
0 écart. Chaque tour compare 40 105 corps d'arguments et 6 849 paires de
montants.

## Rejouer

```bash
cargo build --bin amthe_parser
python3 -m pytest -q sdk/python/test_guard_online_hostile.py
(cd sdk/typescript && npx tsc -p tsconfig.json && node --test dist/test/guard_online_hostile.test.js)
(cd sdk/go && go test -run OnlineGuardAgainstAHostile .)
(cd sdk/java && mvn -q test -Dtest=GuardOnlineHostileTest)
cargo test --lib a_hostile_server
AMTHE_CROSS_STRICT=1 python3 -m pytest -q sdk/python/test_replay_cross_language.py
tests/differential/run.sh "$RANDOM$RANDOM" 20000
```

## Suite du même jour : TLS et serveur muet

Ces deux cas étaient restés « non faits » dans la première version de ce
rapport. Ils sont maintenant faits.

**O3 — Les gardes Python et Rust ne parlaient pas TLS en mode en ligne.**
- C'est un manque, pas une faille : face à un serveur exposé en TLS, ils
  refusaient tout (`status_unavailable`).
- TypeScript, Go et Java lisaient déjà `AMTHE_TLS_CA_PATH`. Python et Rust le
  lisent maintenant aussi, avec `AMTHE_TLS_SERVER_NAME` et les certificats
  client du TLS mutuel. En Rust, il y a aussi `Guard::online_tls(...)`.

**Le même faux serveur, derrière TLS** (Python et Rust). Quatre cas :
- réponse honnête : `valid` ;
- autre nom que celui du certificat : refus ;
- garde en clair face au serveur TLS : refus ;
- `drip` (un octet chiffré toutes les 100 ms) et `slow_record` (une réponse
  signée dont les octets chiffrés partent un par un) : refus en moins de 4 s,
  pour un délai de 2 s.

Le cas `slow_record` a attrapé ma première version de TLS en Rust, avant
tout commit. rustls lit le socket plusieurs fois pour un seul
enregistrement, et chaque lecture recevait le délai entier : le garde a
attendu 60 s. L'échéance est maintenant portée par le socket lui-même, sous
la couche TLS.

Python avait déjà le bon comportement : CPython applique le délai du socket
à toute une lecture TLS. Il a reçu en plus une minuterie qui coupe la
connexion à l'échéance, pour borner aussi la poignée de main et l'envoi.

**Java** reçoit la même coupure, par prudence, pendant la poignée de main
puis pendant l'échange. Je n'ai pas démontré de faille en Java sous TLS : le
même cas n'y est pas testé avec un faux serveur. Go est couvert par
`SetDeadline`, et TypeScript par sa minuterie globale.

**Serveur muet.** Il accepte la connexion, ne lit rien et ne répond rien.
Ce treizième cas est ajouté au faux serveur des cinq SDK. Tous refusent dans
le délai : aucun défaut.

## Non fait

- ~~Le faux serveur TLS contre les gardes TypeScript, Go et Java.~~ Fait le
  même jour, voir `RED_TEAM_2026-12-22_ROUND2.md` : la faille Java sous TLS y
  est démontrée (blocage de 86 s sans la coupure ajoutée ici).
