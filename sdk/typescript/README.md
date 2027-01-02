# amthego (TypeScript)

`npm install amthego` (0.2.19). Le produit s'appelle Amthego ; son protocole,
Amthe.

Client du serveur Amthe pour Node.js (20 et plus), **sans aucune dépendance** :
Ed25519, TCP et HTTP viennent de Node. Il implémente la spécification
`docs/AMTHE_CONTROLE_SPEC_v1.md` et donne exactement ses vecteurs de
conformité, comme les SDK Python, Rust, Go et Java.

```ts
import { AmtheAgent, AmtheGuard, ActionDenied } from "amthego";

const bot = new AmtheAgent("agent_support", { port: 5050 });   // cle dans ~/.amthe/agent_agent_support.key
await bot.register();

// Le plus simple (2026-12-09) : une ligne de chaque cote. Jeton signe par le
// serveur, lie a la cle de l'agent et aux arguments exacts, ou ActionDenied.
await bot.sendCall(url, "refund_order", { order_id: 42, amount: 80 }, { amountArg: "amount" });

// Dans le service qui execute : il ne croit que la cle publique du serveur.
const guard = AmtheGuard.load("amthe_adn.db.server_key.pub");
await guard.execute(req.headers, body, "refund_order", (a) => refund(a), { amountArg: "amount" });
```

**Le plus court (2026-12-18) : `start()`**, comme `amthego.start()` en Python.

```ts
import { start, limits, ActionDenied } from "amthego";

const gate = await start(limits("pay_invoice", { perCall: 500, perDay: 2000,
  perPayeePerDay: 1000, payeeArg: "supplier_id" }));
const payInvoice = gate.guard("pay_invoice", async (a: { supplier_id: string; amount: number }) => pay(a),
  { amountArg: "amount" });

await payInvoice({ supplier_id: "acme", amount: 450 });   // ok
await payInvoice({ supplier_id: "acme", amount: 600 });   // ActionDenied : plus de 500 par appel
await gate.stop();                                        // sinon arrete avec Node
```

`start()` telecharge le serveur pour votre systeme la premiere fois (Linux
x86_64 et arm64, macOS arm64 et Intel, Windows x86_64 ; verifie avec le
`SHA256SUMS` de la release), le lance sur 127.0.0.1, cree les cles, publie les
regles signees par leur auteur et rend une porte. Chaque appel garde recoit
un jeton lie a ses arguments exacts, verifie et consomme avant que la
fonction s'execute. Une action sans regle est refusee ; toute erreur refuse.

- L'etat vit dans `./.amthego/` : les totaux survivent a un redemarrage, et
  le dossier est le meme que pour Python (meme empreinte des regles).
- Regles changees : `RulesChanged`, sauf avec `{ reset: true }` (les
  compteurs repartent a zero).
- `{ onDeny: "message" }` rend la raison du refus au lieu de lever
  `ActionDenied` (utile pour un outil d'agent).
- `{ binary }` ou `AMTHE_BINARY` : un serveur deja installe ; un chemin donne
  est le seul essaye. Derriere un proxy : `NODE_USE_ENV_PROXY=1`.
- Un plafond par appel sans plafond cumule donne un avertissement
  (`onWarning`) : dix appels a 499 passent tous.

`prepareCall` rend le corps et les en-tetes a envoyer par un autre moyen.
Pas a pas : `guard.run(token, action, fn, { amount, proof: bot.prove(token,
body), body, args })` avec `bot.authorize(action, amount, { bindKey: true,
args })`.

Depuis 0.2.0, le garde est **fermé par défaut** : un jeton non lié à la clé
de l'agent (`unbound_token`) ou sans arguments fixés (`unbound_args`) est
refusé. Pour désactiver une vérification, il faut le dire :
`{ requireProof: false }`, `{ requireArgs: false }`, ou
`AMTHE_REQUIRE_PROOF=0` / `AMTHE_REQUIRE_ARGS=0`.

- `AmtheAgent` : `register()`, `authorize(action, amount?)`, `act(action, fn)`,
  `requestAction()`, `sendRelations()`, `policy()`, et
  `publishPolicy(relations, cleServeur)`. Cette dernière envoie avec
  `policy_seq`, vérifie le reçu signé par le serveur pour ce message exact,
  et lève `PolicyNotConfirmed` sans reçu valide (spécification, section 6.4).
- `AmtheGuard.run` refuse :
  - un jeton absent ou falsifié ;
  - un jeton pour une autre action, un autre agent ou un autre montant ;
  - un jeton non lié à la clé de l'agent, ou sans preuve valide pour ce
    corps de requête ;
  - un jeton sans arguments fixés, ou pour d'autres arguments ;
  - un jeton expiré, ou déjà utilisé.
- **Contrôle (2026-11-25) :**
  - `revokeKey`, `enrollKey` : révocation d'une clé volée (section 5.5) ;
  - `emergencyStop(scope, on)` : arrêt d'urgence (section 7.4) ;
  - `authorize(action, amount, { approvalId, waitMs })`, `pendingApprovals`,
    `approve`, `reject` : accord humain (section 7.5), avec `ApprovalRequired` ;
  - `new AmtheGuard(cle, { online: { host, port } })` (ou
    `AMTHE_GUARD_ONLINE=hote:port`) : vérifie en direct que le jeton vaut
    encore, ni révoqué ni arrêté (section 7.6), et le consomme sur le serveur ;
  - `new AmtheGuard(cle, { replayDir })` (ou `AMTHE_REPLAY_DIR`, 2026-12-22) :
    un jeton ne s'exécute qu'une fois, même après un redémarrage ou dans
    plusieurs processus de la même machine (un fichier créé de façon
    exclusive par étape, comme le garde Go). Sans cela, la mémoire est dans
    le processus.
    Une horloge renvoyée plus loin en arrière que `skew` après un jeton
    accepté est refusée (`clock_went_back`) ; l'heure la plus récente est
    gardée dans `replayDir/clock`, partagé avec les gardes Go et Java.
- **Données :**
  - `sendTree`, `fetchTree`, `commitTree` : arbres JSON imbriqués, avec les
    mêmes relations et la même empreinte que le SDK Python (vecteurs dans
    `test/tree_vectors.json`) ;
  - `policyText("symboles" | "compact")`, `sendCompact(dest, texte)` et
    `encode`, `encodeSymbols`, `decode` : le Amthe compact, identique au
    Python sur 900 encodages (`test/compact_vectors.json`) ;
  - `encodeTreeIndented`, `decodeTreeIndented` (2026-11-29) : l'arbre
    indenté, avec le mode tolérant, les en-têtes attendus (`headers`) et
    `treeHeaders`. Il donne le même texte et la même lecture que le SDK
    Python, sur 25 documents, dont de vraies réponses d'API et des valeurs
    pièges (`test/tree_indented_vectors.json`, produit par
    `scripts/make_tree_indented_vectors.py`). Deux différences de texte
    seulement, jamais de valeur : un nombre comme 1e-7 s'écrit à la façon
    de JavaScript, et une clé qui ressemble à un entier passe en premier.
  - `encodeTreeV2`, `decodeTreeV2`, `isTreeV2`, `treeV2Guide` (2027-01-02) :
    l'arbre v2, plus court, pour des données qu'un modèle lit
    ([spécification](../../docs/AMTHE_ARBRE_V2_SPEC.md)). Mêmes textes, mêmes
    lectures et mêmes refus que le SDK Python (`conformance/tree_v2/vectors.json`,
    produit par `scripts/make_tree_v2_vectors.py`).
  - les formes de documents (2026-12-21) : `encodeSerie`, `encodeGraphe`,
    `encodeConversation`, `encodeAppels`, `encodeMatrice`, `encodeMixte`,
    `encodeChangements`, `encodeRelationnel`, chacune avec son
    `decode...`, `ENCODERS` et `DECODERS`, et `diff` / `apply` (JSON
    Patch). Mêmes textes, mêmes valeurs et mêmes refus que le SDK Python
    sur 540 documents, 3 040 textes abîmés ou écrits à la main et 600 cas
    de diff et d'apply (`test/formes_vectors.json`, produit par
    `scripts/make_formes_vectors.py`). Mêmes deux différences de texte que
    l'arbre indenté ; de plus, JavaScript ne distingue pas 1 de 1.0. Le
    format de date d'une série lit et écrit comme Python 3.13 et glibc :
    `%Y %m %d %e %H %M %S %%`, drapeaux `-` `_` `0` `#`, largeur, `%Om`.
  - le AMTHE polymorphe (2026-12-21) : `encodeAuto(data, tache?)` choisit
    la forme (la moins chère en tokens, ou la plus fiable mesurée si un
    modèle doit `"lire"` ou `"ecrire"`) et écrit `#amthe <forme>` en tête ;
    `decodeAuto` relit. Aussi `chooseFormat`, `candidates`, `dataKind`,
    `estimateTokens`, et les formes `complet` (`encodeFull`), `arbre_ids`
    (`encodeTree`), `objets` (`encodeObjects`) et `strict`
    (`encodeStrict`), chacune avec son `decode...`. Même choix, même texte
    et même lecture que le SDK Python sur 545 documents et 1 655 textes
    abîmés ou écrits à la main (`test/auto_vectors.json`, produit par
    `scripts/make_auto_vectors.py`).
- **Politique (2026-12-05) :** `verifyPolicy`, `simulatePolicy`,
  `policyBundle`, et le moteur local `LocalPolicy`, qui décide en environ
  1 µs à partir d'un paquet signé par le serveur (mêmes décisions que le
  serveur ; voir `AGENTS.md`, « Embedded mode »).
- **Rejeu d'une décision (2026-12-21) :** `replayDecision({ seq })` redécide
  une décision inscrite avec la politique d'alors et celle d'aujourd'hui, et
  dit si l'agent, un changement de politique ou une ambiguïté est en cause
  (spec 8.2.1). En lot : `replayDecisions({ fromSeq, toSeq?, agent?,
  verdict?, limit? })`, page par page avec `nextSeq`.
- **Reçus et grand livre (2026-12-21) :** `reportExecution`,
  `executionStatus`, `reportLedger`, `submitEvidence`, `voidEvidence` ;
  avec `serverKey`, la signature du serveur est vérifiée
  (`verifyExecutionReceipt`, `verifyLedgerEntry`). Même montant exact que
  Python (`ledgerAmount`).
- **Pont OAuth (2026-12-21) :** `agent.authorizeOauth(action, audience,
  montant?)` donne le jeton Amthe et un JWT signé par le serveur ;
  `verifyAmtheAccessToken` le vérifie chez l'API. `verifyJwt` (RS256,
  ES256, EdDSA), `JwksCache` et `verifyJwtWithJwks` vérifient un jeton
  d'un fournisseur d'identité, mêmes raisons de refus que Python.
- **Gardes de frameworks (2026-12-21) :** `guardLangchainTool`
  (LangChain.js, LangGraph `ToolNode`), `guardOpenAITool` (OpenAI Agents
  SDK), `guardAiSdkTool` / `guardAiSdkTools` (Vercel AI SDK), à partir
  d'un `Gate` de `start()`. Refusé : l'outil ne tourne pas, le modèle reçoit
  la raison (ou `onDeny: "raise"`). Aucune dépendance ajoutée ; testé avec
  `@langchain/core` 1.5, `@langchain/langgraph` 1.8, `@openai/agents` 0.24
  et `ai` 7.1.
- Même fichier de clé que le SDK Python (`~/.amthe/agent_<nom>.key`, en
  clair ou chiffré avec `AMTHE_KEY_PASSPHRASE`) : un agent garde la même
  identité dans les deux langages.

Tests : `npm test`. Il construit le SDK, vérifie les vecteurs de
conformité, puis lance les tests en direct contre `target/debug/amthe_parser`
(`cargo build --bin amthe_parser`).
