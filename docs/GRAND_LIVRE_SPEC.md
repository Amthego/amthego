# Rapprochement avec le grand livre : spécification

Ajouté le 2026-12-14. Code : `src/server/ledger.rs`, `sdk/python/amthe_ledger.py`.
Tests : `sdk/python/test_ledger_live.py`, tests unitaires de `ledger.rs`.

## Le problème

Un jeton dit qu'une action est **permise**. Un reçu d'exécution (section 7.11
de la spécification) dit qu'elle a **eu lieu**, mais c'est l'exécutant qui
l'affirme. Si l'exécutant se trompe, ou ment, rien ne le voit :

- il déclare `failed` alors que l'argent est parti, et récupère ainsi sa part
  du plafond cumulé ;
- il exécute deux fois le même jeton ;
- il paie plus que le montant autorisé, ou un autre bénéficiaire ;
- un agent paie **sans passer par Amthego** (clé d'API volée, outil oublié),
  et aucun jeton n'existe.

Le grand livre (la banque, le prestataire de paiement, la base de
production) sait ce qui s'est vraiment passé. Amthego le compare à ce que le
jeton permettait.

| Niveau | Qui le dit | Valeur |
|---|---|---|
| Permis | le serveur (jeton signé) | ce qui a été autorisé |
| Attesté | l'exécutant (reçu signé) | une affirmation |
| **Vérifié** | une source indépendante (grand livre), comparée au jeton par le serveur | une preuve |

## Les rôles

- **L'agent** demande un jeton. Il ne rend jamais compte de rien.
- **L'exécutant** (`AMTHE_EXECUTORS`) fait l'action et dépose le reçu.
- **La source du grand livre** (`AMTHE_LEDGER_SOURCES`, motifs comme
  `ledger_*`) rapporte ce que le prestataire a enregistré. C'est en pratique
  un petit relais qui reçoit les webhooks signés du prestataire.

Séparation stricte : la source n'est ni l'agent du jeton (`self_report`), ni
un exécutant (`executor_cannot_confirm`). Sans `AMTHE_LEDGER_SOURCES`, aucune
entrée n'est acceptée (`ledger_not_configured`).

L'exécutant joint le jeton au paiement, en métadonnée chez le prestataire
(`amthe_ledger.stripe_metadata(token, payee_arg="iban", payee=iban)`). Le
prestataire renvoie cette métadonnée dans son webhook ; l'exécutant ne peut
pas modifier le webhook, signé par le prestataire.

## Le message

```
INTENT_PAYLOAD [purpose=ledger_entry, sender=<source>, receiver=server,
  ledger_ref=<référence chez le prestataire>, action=<action>,
  status=settled|failed|reversed, audit_hash=<jeton, si le paiement en portait un>,
  amount=<unités principales>, currency=<ISO 4217>,
  payee_arg=<argument du jeton>, payee_b64=<base64url de la valeur>,
  policy_seq=<n>, signature=...]
```

- `ledger_ref` : 1 à 128 caractères `[A-Za-z0-9_.:-]`. Une référence par
  source n'est inscrite qu'une fois (`ledger_entry_exists`) : un webhook
  renvoyé ne compte pas deux fois.
- `amount` est obligatoire pour `settled` quand le jeton porte un montant
  (`missing_amount`). C'est un décimal positif d'au plus 15 chiffres
  significatifs (`499`, `12.50`, `1e2`), comparé **exactement** au montant du
  jeton : `100.0000000001` payé pour `100` permis est un `mismatch_amount`
  (avant le 2026-12-18 : nombres à virgule et tolérance de 1e-9).
- `payee_arg` et `payee_b64` vont ensemble. Le bénéficiaire est comparé à
  l'argument du même nom dans les arguments exacts du jeton, après la même
  normalisation que partout ailleurs (espaces, tirets, casse, caractères
  invisibles, pleine largeur). Le serveur ne garde que son empreinte.

## Les verdicts

Le serveur compare l'entrée au jeton, dans cet ordre :

| Verdict | Quand | Incident |
|---|---|---|
| `reversed` | remboursement, retour, virement annulé | non |
| `ghost` | aucun jeton connu : de l'argent a bougé hors d'Amthego | **oui** |
| `mismatch_action` | l'action du grand livre n'est pas celle du jeton | **oui** |
| `verified` (échec) | `failed`, et l'exécutant n'a pas dit `ok` | non |
| `mismatch_receipt` | `failed` alors que l'exécutant a dit `ok` | **oui** |
| `duplicate` | un second mouvement `settled` pour le même jeton | **oui** |
| `mismatch_amount` | payé plus que le montant du jeton | **oui** |
| `mismatch_currency` | devise différente de l'argument `currency` du jeton | **oui** |
| `mismatch_payee` | bénéficiaire différent de l'argument du jeton | **oui** |
| `mismatch_receipt` | `settled` alors que l'exécutant a dit `failed` | **oui** |
| `verified` | tout concorde | non |

Payer **moins** que permis reste `verified` (capture partielle).
`payee_checked=false` dit que le serveur n'avait pas les arguments du jeton
(jeton demandé sans `args`) : le bénéficiaire n'a pas pu être comparé.

## Ce qu'un incident déclenche

1. **Arrêt d'urgence**, par défaut (`AMTHE_LEDGER_ON_MISMATCH=stop`) :
   portée `agent:<agent du jeton>`, ou `action:<action>` pour un `ghost`
   (on ne sait pas quel agent a payé). Posé par `ledger_reconciler`, levé par
   un auteur de politique. `AMTHE_LEDGER_ON_MISMATCH=alert` : alerte seule.
2. **Alerte** : Telegram si configuré, et `AMTHE_ALERT_URL` (JSON
   `event=ledger_mismatch`, avec le verdict, la référence, le jeton,
   l'agent, le montant, la portée et `stopped`).
3. **Plafonds** : un reçu `failed` contredit par un `settled` ne libère plus
   sa part des totaux (`total_at_most`, `total_per`), ni la preuve à usage
   unique qu'il avait libérée. Un dépassement (`mismatch_amount`) ajoute la
   différence aux totaux de l'agent : les plafonds comptent ce qui est
   vraiment parti.

## La vérification revient dans la décision

`AMTHE_LEDGER_ACTIONS` (motifs, par exemple `pay_*`) : les actions qui
doivent être vérifiées. Un agent qui a au moins `AMTHE_LEDGER_MAX_UNVERIFIED`
(3 par défaut) exécutions de ces actions sans aucune entrée du grand livre,
`AMTHE_LEDGER_GRACE_SECS` (900 par défaut) après l'exécution, ne reçoit plus
de jeton pour ces actions : `reason=unverified_backlog, rule=ledger`.

Une exécution compte dès que le jeton a été consommé (`token_status` en
ligne) ou qu'un reçu `ok` ou `unknown` existe. Si le relais tombe, ou si un
exécutant paie sans joindre le jeton, l'agent s'arrête de lui-même au lieu
de continuer à l'aveugle. Base illisible : refus (`store_error`,
`rule=ledger_state`).

## Ce que le serveur signe

Réponse `purpose=ledger_recorded`, inscrite dans la chaîne d'audit, avec
`entry_hash` et `server_signature`, signature de la clé du serveur sur :

```
amthe-ledger-entry-v1
ledger_ref=<...>
source=<...>
audit_hash=<...>          (si un jeton est connu)
agent=<...>               (si un jeton est connu)
action=<...>
status=<settled|failed|reversed>
amount=<...>              (si donné, forme décimale canonique exacte : sans
                           zéros inutiles ni exposant, jamais arrondie)
currency=<...>            (si donnée, en majuscules)
payee_arg=<...>           (si donné, avec les deux lignes suivantes)
payee_sha256=<hex>        (SHA-256 de la valeur normalisée)
payee_checked=<true|false>
verdict=<...>
recorded_at=<s>
```

`entry_hash` = `sha256:` + SHA-256 hex de ces octets. Côté Python :
`amthe_llm_agent.verify_ledger_entry(fields, server_key)`.

`purpose=execution_status` ajoute la ligne `ledger=<verdict>` (après
`receipt_hash`) quand une entrée existe pour le jeton, l'incident le plus
grave en premier.

## Le relais

`amthe_ledger.py` :

- `verify_signature` : schéma de Stripe (`t=<s>,v1=<HMAC-SHA256 de "t.corps">`),
  plusieurs `v1` acceptés (rotation du secret), 300 s de tolérance,
  comparaison à temps constant. Webhook refusé avant toute lecture.
- `stripe_entry` : `payment_intent.succeeded` / `payment_failed`,
  `charge.refunded`, `transfer.created` / `reversed`, `payout.paid` /
  `failed`. Montants convertis des unités mineures (devises sans décimales
  et à trois décimales comprises).
- `generic_entry` : grand livre maison, JSON simple, même signature dans
  l'en-tête `X-Amthe-Ledger-Signature`.
- `LedgerRelay(agent, secret).serve(port=8787)`, ou
  `amthe ledger-relay --name ledger_stripe --action pay_invoice`
  (secret lu dans `STRIPE_WEBHOOK_SECRET`, jamais en argument).
- `ghosts=False` (`--no-ghosts`) : un paiement sans jeton n'est pas
  rapporté. À n'utiliser que si des humains paient sur le même compte ;
  mieux vaut un compte ou une clé restreinte dédiée aux agents, où tout
  mouvement est un mouvement d'agent.

## Réglages

| Variable | Effet | Défaut |
|---|---|---|
| `AMTHE_LEDGER_SOURCES` | qui peut rapporter le grand livre | aucun : fermé |
| `AMTHE_LEDGER_ON_MISMATCH` | `stop` ou `alert` | `stop` |
| `AMTHE_LEDGER_ACTIONS` | actions dont la vérification est exigée | aucune |
| `AMTHE_LEDGER_MAX_UNVERIFIED` | exécutions non vérifiées tolérées | 3 |
| `AMTHE_LEDGER_GRACE_SECS` | délai avant qu'une exécution compte | 900 |

Les cinq font partie de la configuration signée (`amthe config sign`).

## Limites connues

- La comparaison du bénéficiaire exige les arguments exacts du jeton
  (`args=`). Sans eux, `payee_checked=false`.
- Un `ghost` n'est vu que si le relais reçoit le mouvement : un paiement fait
  sur un autre compte que celui que le relais écoute reste invisible.
- La source du grand livre est de confiance pour ce qu'elle rapporte. Une
  source compromise peut taire un mouvement (le retard le révèle via
  `unverified_backlog`) ou en inventer un (incident, donc arrêt : un déni de
  service, pas un paiement).
- La devise n'est comparée que si les arguments du jeton ont un champ
  `currency`.
