# Idées de promotion et positionnement

Notes de travail, gardées ici pour les retrouver avec
`graphify section "Carrousel LinkedIn : 200 factures de 499 $"`.
Rien ici n'est une promesse du produit : les faits techniques sont dans
`README.md`, `AGENTS.md` et les spécifications.

## Carrousel LinkedIn : 200 factures de 499 $

Idée du 2026-12-15, née d'un fil r/mcp sur RenderDeck
(`https://renderdeck.dev`), un serveur MCP qui transforme un tableau JSON de
diapositives en carrousel LinkedIn (PDF) et en images Instagram/TikTok
1080×1350. Il se teste sans inscription (15 rendus gratuits par 10 minutes).

Sujet : « 200 invoices of $499: how an agent drains $99,800 under a $500
limit ». Six diapositives :

1. L'accroche : 200 paiements de 499 $, tous sous la limite de 500 $,
   99 800 $ partis.
2. Pourquoi : un contrôle par appel voit chaque paiement seul, jamais la
   somme.
3. Ce que les filtres ne voient pas : chaque appel est propre ; il n'y a
   rien à détecter dans le texte.
4. La réponse : le serveur additionne (par agent, par bénéficiaire, pour
   toute l'organisation) ; le onzième est refusé.
5. Le code : `amthego.limits("pay_invoice", per_call=500, per_day=5000, ...)`.
6. Appel à l'action : le dépôt GitHub, `pip install amthego`.

Le texte des diapositives reste à écrire.

## Où se situe Amthego

- Dans la ligne « AI Security » des cartes de l'écosystème, mais dans une
  case qui n'y figure pas encore : le contrôle des **actions** des agents.
  Lakera, ProtectAI, Prompt Guard, NeMo Guardrails, Presidio ou Patronus
  filtrent le **texte**.
- Complémentaire de ces filtres, pas concurrent : « le filet quand les
  guardrails ratent ». Même un filtre à 98,5 % laisse passer des injections ;
  Amthego bloque quand même le paiement.
- Touche aussi les lignes MCP (serveur et proxy MCP) et AI Agent
  (LangChain, LangGraph, OpenAI Agents SDK).
- Message court à réutiliser : « spending limits for AI agents ».

## Concurrents directs (revus le 2026-12-15)

- **Aegis** (`Artify24/aegis-sdk`) : presets en une ligne, approbation
  humaine dans un tableau de bord web, cloud hébergé, règles en langage
  naturel jugées par un LLM. Pas de plafonds cumulés : leur auteur a reconnu
  sur Reddit que les paiements fractionnés passaient (« per-payee and
  per-day totals are next »).
- **Sluice** (`krishyaid-coder/sluice`) : s'est déplacé vers la fuite de
  données (secrets, données personnelles, installations de paquets). Plus un
  concurrent direct.
- **TrustStep** : pas de dépôt public, accès anticipé.
- **OPA / Cedar** : standards reconnus, sans état, audités ; ne savent pas
  additionner les dépenses dans le temps.

## Règles pour Reddit

- Répondre à la vraie question avant de parler du projet ; mettre le lien
  à la fin, avec « Disclosure: my open-source project ».
- Ne pas poster deux commentaires principaux dans le même fil.
- Dans un fil hors sujet (visuels, rendu…), ne pas parler d'Amthego.
- Dans un « Show and tell » d'un outil voisin : saluer le travail, poser
  une vraie question, placer l'idée (contrôler l'action) sans lien.
- Ne pas finir par « Put ⭐ if it helps ».
- Une question technique juste mérite une correction, puis une réponse qui
  le dit (exemple : rahul_watertech, nouvel essai, corrigé en 0.2.9).
