# Plafonds cumulés anti-abus — spécification

État : 2026-12-14. Ce document rassemble en un seul endroit ce que le serveur
AMTHE fait contre le **fractionnement** : beaucoup de petites actions, chacune
permise, qui ensemble dépassent ce qu'un humain aurait accepté. La forme
normative des conditions reste celle de `AMTHE_CONTROLE_SPEC_v1.md` §6.2 ;
ce document en précise la sémantique, les garanties et les limites.

Les mots DOIT, NE DOIT PAS et PEUT ont le sens de la RFC 2119.

## 1. Menace

> Un agent a le droit de payer jusqu'à 500 $ par facture à un fournisseur.
> Manipulé (injection dans une facture, un courriel, une page), il génère
> 200 factures de 499 $ avec des numéros distincts. Chaque paiement respecte
> la règle ; le compte est vidé.

Variantes couvertes :

| # | Attaque | Parade |
|---|---|---|
| F1 | Beaucoup de montants sous le plafond unitaire, un seul agent | `total_at_most` / `total_above` + `total_window_secs` |
| F2 | Même chose, répartie entre plusieurs agents ou exécutions | `total_per=<argument>` (le bénéficiaire, tous agents confondus), `total_scope=all` (le budget de l'action, tous agents) |
| F3 | Même bénéficiaire écrit différemment (`ACME-42`, `acme 42`, espace insécable, caractères invisibles, pleine chasse) | normalisation NFKC de `total_per` |
| F4 | Beaucoup d'actions, montants nuls ou faibles | `count_above` / `count_at_most` + `count_window_secs` |
| F5 | Deux demandes simultanées qui passent chacune sous le plafond | lecture, décision et réservation sous un même verrou |
| F6 | Faire « oublier » au serveur ce qu'il a déjà permis | §4 : refus si l'état est illisible ; pas de troncature de l'historique |
| F7 | Montant dans une autre devise pour passer sous un seuil nu | `currency=` / `currency_not_in=` |
| F8 | Rafale de demandes | `AMTHE_ANOMALY_MAX_PER_MIN` (arrêt d'urgence de l'agent) |

## 2. Primitives

Toutes sont des attributs d'une règle
`RELATION [type=PERFORM, subject=<agent|role:x|group:x>, object=<action>, modality=MAY|MUST_NOT, ...]`.

### 2.1 Total par agent

- `total_at_most=X` : la règle ne s'applique que si
  `montant demandé + montants déjà permis à CET agent pour CETTE action ≤ X`.
- `total_above=X` : seulement si ce total dépasse `X`.
- `total_window_secs=W` : seuls les montants permis dans les `W` dernières
  secondes comptent (fenêtre glissante). Sans `W` : depuis toujours.

### 2.2 Total par valeur d'argument

- `total_per=<arg>` (avec `total_above` ou `total_at_most`) : le total compte
  les montants déjà permis pour la **même valeur** de `<arg>`, **tous agents
  confondus**, au lieu de ceux de l'agent.
- La valeur est lue dans les arguments liés au jeton (`args_b64`, dont le
  hachage doit être `args_sha256`). Elle est normalisée (NFKC, minuscules,
  sans espaces, tirets ni caractères invisibles). Depuis le 2026-12-18, un
  nombre (JSON ou texte) est ramené à sa valeur, sans signe : `7`, `7.0`,
  `"07"`, `"+7"` et `"7e0"` partagent un seul plafond (audit « Break
  Amthego », V2 : avant, 1996 passaient pour un plafond de 1000).
- Argument absent ou illisible (objet, liste) : **prudence** (§4).

### 2.3 Quota en nombre

- `count_at_most=N` / `count_above=N`, avec `count_window_secs=W` : nombre
  d'actions de ce type déjà permises à l'agent dans la fenêtre, **plus celle-ci**.

### 2.4 Ce qui est compté

- Un montant est **réservé au moment où le jeton est émis**, avant toute
  exécution.
- Un reçu d'exécution `failed`, déposé par un exécutant
  (`AMTHE_EXECUTORS`) et jamais par l'agent lui-même, rend la part. `ok`,
  `unknown` et un jeton expiré sans reçu la gardent : l'argent a peut-être
  bougé.
- Montant : nombre fini, ≥ 0, au plus 15 chiffres significatifs. Un montant
  négatif est illisible (`invalid_amount`) et ne peut donc pas faire
  « rembourser » un total.

## 3. Recette contre la menace du §1

Serveur en refus par défaut (`AMTHE_ACTION_DEFAULT=deny`) :

```
# 500 au plus par facture, 5 000 au plus par 24 h pour cet agent
RELATION [type=PERFORM, subject=bot, object=pay_invoice, modality=MAY,
          amount_at_most=500, total_at_most=5000, total_window_secs=86400]

# 2 000 au plus par fournisseur et par 24 h, quel que soit l'agent
RELATION [type=PERFORM, subject=bot, object=pay_invoice, modality=MUST_NOT,
          total_above=2000, total_window_secs=86400, total_per=supplier_id,
          reason="plafond fournisseur"]

# 20 paiements au plus par 24 h
RELATION [type=PERFORM, subject=bot, object=pay_invoice, modality=MUST_NOT,
          count_above=20, count_window_secs=86400, reason="trop de paiements"]
```

Résultat des 200 factures de 499 $ : la 5ᵉ est refusée par le plafond
fournisseur (5 × 499 = 2 495 > 2 000). Avec un fournisseur différent à chaque
facture, la 11ᵉ est refusée par le total de l'agent (11 × 499 > 5 000) ; de
toute façon, la 21ᵉ l'est par le quota. Perte maximale : **5 000 $ par 24 h**,
fixée par écrit, au lieu du solde du compte.

Sur un serveur qui permet par défaut, chaque plafond DOIT s'écrire en
`MUST_NOT ... total_above=` : une permission `MAY ... total_at_most=` qui
cesse de s'appliquer laisse alors la place à la permission par défaut.

Pour les bénéficiaires **nouveaux**, `AMTHE_APPROVAL_NEW_VALUES=pay_invoice:supplier_id`
exige un accord humain la première fois, puis au-delà du plus grand montant
approuvé. L'agent ne peut pas inventer 200 fournisseurs sans 200 accords.

Pour vérifier la politique effective d'un agent : `amthe_policy` (MCP) ou
`purpose=policy_query`. Le serveur y affiche le montant déjà engagé
(`spent_now=`).

## 4. Garanties DEVANT être tenues

1. **Atomicité.** Lecture des totals, décision et inscription du nouveau
   montant DOIVENT se faire sous le même verrou du magasin. Deux demandes
   simultanées ne peuvent pas passer ensemble sous un plafond.
2. **Prudence.** Une condition non évaluable (montant absent, valeur
   `total_per` illisible) DOIT faire appliquer une interdiction et NE DOIT
   PAS faire appliquer une permission.
3. **Refus si l'état cumulé est illisible** (2026-12-14). Si la lecture des
   montants déjà permis, des totaux par valeur ou de l'historique échoue, la
   demande DOIT être refusée (`reason=store_error`, `rule=cumulative_state`).
   Un historique vide n'est jamais une valeur de repli.
4. **Historique complet dans la fenêtre** (2026-12-14). Pour les quotas et
   les séquences, le serveur DOIT lire **toutes** les actions comptées dans
   la fenêtre, sans plafond de lignes, et seulement les actions que les
   règles comptent. Fenêtre écrite : respectée telle quelle, même au-delà de
   30 jours. Sans fenêtre : 30 jours. Quand plusieurs règles de la même
   action ont des fenêtres différentes, l'historique couvre la plus longue,
   et une règle sans fenêtre compte alors tout l'historique lu (sens prudent
   pour une interdiction).
5. **Le serveur compte, pas le modèle.** Aucun total n'est calculé par
   l'agent ni transmis par lui.

## 5. Failles corrigées le 2026-12-14

| Faille | Avant | Après |
|---|---|---|
| Erreur de lecture SQLite pendant la décision | historique vide, donc total à 0 : `total_at_most` / `count_at_most` laissaient passer, `after_action` ne voyait plus la séquence interdite | refus `store_error` |
| Historique limité aux **10 000 dernières** autorisations de l'agent, toutes actions confondues | 10 000 lectures anodines (`read_issues`) faisaient sortir de l'historique le `read_secrets` ou les paiements comptés : la séquence interdite et le quota étaient contournés | lecture des seules actions comptées, sans plafond |
| Fenêtre écrite de plus de 30 jours | coupée à 30 jours en silence : `count_at_most=12 count_window_secs=7776000` (90 j) comptait 30 j | fenêtre respectée |
| Erreur SQLite pendant l'**inscription** du montant permis | erreur journalisée, jeton émis quand même : le montant n'était pas réservé, et la demande suivante pour le même client passait sous le plafond sans le voir | refus `store_error` (`rule=cumulative_state`) |

Tests : `history_is_not_pushed_out_by_other_actions` (`src/adn_store.rs`),
`test_a_reservation_that_cannot_be_written_gives_no_token`
(`sdk/python/test_action_authorization_live.py`).

Si l'inscription par agent réussit et que l'inscription par valeur échoue,
le refus laisse la part de l'agent inscrite : le total de l'agent compte un
montant qui n'a pas reçu de jeton. L'erreur va dans le sens prudent.

## 6. Limites connues (non couvertes)

- **Budget global (fait le 2026-12-14) :** `total_scope=all` additionne les
  montants de **tous** les agents pour l'action, sur la fenêtre écrite
  (`MUST_NOT pay_invoice total>20000 window=86400 total_scope=all`). La
  règle s'écrit pour chaque agent ou rôle qu'elle doit couvrir ; la somme,
  elle, compte tout le monde. État illisible : refus. Incompatible avec
  `total_per` (déjà tous agents). Test : `sdk/python/test_global_cap_live.py`.
- **Pas de détection statistique** des montants « juste sous le seuil ».
  Approximation : un quota en nombre sur les gros montants
  (`MUST_NOT pay_invoice amount_above=400 count_above=3 count_window_secs=86400`
  ne refuse que les montants > 400, mais le quota compte tous les paiements
  permis de l'action, gros ou petits).
- **La table `authorizations`** n'est pas couverte par la vérification
  d'intégrité de la chaîne d'audit au démarrage. Quelqu'un qui a un accès en
  écriture au fichier SQLite peut effacer des montants. L'audit, lui, est
  chaîné.
- **Plafonds par devise :** un total additionne des nombres nus. Un plafond
  sans `currency=` mélange les devises.
- **Mauvaise règle :** le serveur applique la politique écrite. Une politique
  sans plafond cumulé (par exemple `send_payment` limité à 50 par appel et
  rien d'autre) laisse passer N × 50. `amthe_policy` le montre : aucune
  ligne `total_` ni `count_`.

## 7. Travaux proposés

1. ~~`total_scope`~~ : fait le 2026-12-14 (`total_scope=all`).
2. Avertissement dans `amthe_policy` / `policy_verify` : une permission avec
   montant **sans** plafond cumulé ni quota est signalée (« fractionnement
   possible »).
3. Couvrir `authorizations` et `authorization_values` par la vérification
   d'intégrité au démarrage.
