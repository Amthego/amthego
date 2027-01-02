# Amthego documentation

Start with the [tutorial](TUTORIAL.md). Pages marked FR are in French, the
project's working language; the ones a new user needs are in English.

## Use it

| Page | Language | For |
|---|---|---|
| [TUTORIAL.md](TUTORIAL.md) | EN | install to a guarded agent in 15 minutes (tested in CI) |
| [INTEGRATIONS.md](INTEGRATIONS.md) | EN | LangChain, LangGraph, OpenAI Agents, CrewAI, MCP, Claude Code, A2A, any language (tested in CI) |
| [QUICKSTART.md](QUICKSTART.md) | EN | one risky action of an existing system, with a separate server |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | EN | every refusal reason and error message, and what to do |
| [REFERENCE.md](REFERENCE.md) | EN | settings, formats, features, measurements, comparisons, limitations |
| [SEVERAL_SERVERS.md](SEVERAL_SERVERS.md) | EN | several servers on one machine (SQLite) or several machines (PostgreSQL): setup, TLS, outages, throughput |
| [PILOT.md](PILOT.md) | EN | a two-to-four-week trial on one real action |
| [CLAUDE_AI.md](CLAUDE_AI.md) | FR | Amthego as a claude.ai connector (`amthe mcp-remote`) |
| [../AGENTS.md](../AGENTS.md) | EN | for an AI agent reading the repository: commands with real outputs |

## Build on it

| Page | Language | For |
|---|---|---|
| [AMTHE_CONTROL_SPEC_v1_EN.md](AMTHE_CONTROL_SPEC_v1_EN.md) / [AMTHE_CONTROLE_SPEC_v1.md](AMTHE_CONTROLE_SPEC_v1.md) | EN / FR | the protocol: wire format, signatures, identity, rules, tokens, audit, errors |
| [openapi.yaml](openapi.yaml) | EN | the REST API (OpenAPI 3.1), checked against a running server |
| [../conformance/](../conformance) | | test vectors and a black-box server tester |
| [ARCHITECTURE_EN.md](ARCHITECTURE_EN.md) / [ARCHITECTURE.md](ARCHITECTURE.md) | EN / FR | the control path, keys, trust boundaries / every module of the server |
| [PLAFONDS_CUMULES_SPEC.md](PLAFONDS_CUMULES_SPEC.md) | FR | caps that add up: totals, windows, per payee, organization budget, counts |
| [GRAND_LIVRE_SPEC.md](GRAND_LIVRE_SPEC.md) | FR | reconciliation with the payment provider's records |
| [AMTHE_ARBRE_INDENTE_SPEC.md](AMTHE_ARBRE_INDENTE_SPEC.md) | FR | the indented tree form, for data given to models |
| [AMTHE_TREE_V2_SPEC_EN.md](AMTHE_TREE_V2_SPEC_EN.md) | EN | the indented tree, version 2: fewer tokens, for data a program writes and a model reads |
| [AMTHE_ARBRE_V2_SPEC.md](AMTHE_ARBRE_V2_SPEC.md) | FR | the same, in French |
| [AMTHE_MASTER.md](AMTHE_MASTER.md) | FR | the architecture around that format: what it asks for, what exists, what is missing |
| [../conformance/tree_v2/](../conformance/tree_v2/README.md) | EN | its vectors, a program that checks any implementation, and a reading test for large models |
| [AMTHE_DELIBERATION_v6.md](AMTHE_DELIBERATION_v6.md) | FR | deliberation between models (draft) |
| [AMTHE_SPEC_v5_0.md](AMTHE_SPEC_v5_0.md) | FR | the original language (modalities, uncertainty, provenance) |
| [PRINCIPES.md](PRINCIPES.md) | FR | founding principles |

## Security

| Page | Language | For |
|---|---|---|
| [BREAK_ME_HALL_OF_FAME.md](BREAK_ME_HALL_OF_FAME.md) | EN | attacks that got through, and their fixes |
| [RED_TEAM_2026-11-27.md](RED_TEAM_2026-11-27.md), [RED_TEAM_2026-12-02.md](RED_TEAM_2026-12-02.md), [RED_TEAM_2026-12-05.md](RED_TEAM_2026-12-05.md), [RED_TEAM_2026-12-22.md](RED_TEAM_2026-12-22.md), [RED_TEAM_2026-12-22_CLOCK.md](RED_TEAM_2026-12-22_CLOCK.md), [RED_TEAM_2026-12-22_ONLINE.md](RED_TEAM_2026-12-22_ONLINE.md) | FR | internal attack reviews |
| [RED_TEAM_2026-12-22_MULTI.md](RED_TEAM_2026-12-22_MULTI.md), [RED_TEAM_2026-12-22_ROUND2.md](RED_TEAM_2026-12-22_ROUND2.md), [RED_TEAM_2026-12-23.md](RED_TEAM_2026-12-23.md) | EN | internal attack reviews: several servers, PostgreSQL, outages, code review |
| [MULTI_SERVER_PLAN.md](MULTI_SERVER_PLAN.md) | EN | how several servers were built and measured (design record) |
| [AUDIT_SCOPE.md](AUDIT_SCOPE.md) | EN | scope and brief for an external security review |
| [THREAT_MODEL.md](THREAT_MODEL.md) | EN | what Amthego blocks and does not block, and the guarantees of each SDK's guard |
| [releases/](releases) | EN | release notes, with the fixes of each version |

## Project

| Page | Language | For |
|---|---|---|
| [../ROADMAP.md](../ROADMAP.md) | FR | what is done, what remains |
| [../LICENSING.md](../LICENSING.md) | FR | the two licenses |
| [ABONNEMENTS.md](ABONNEMENTS.md) | FR | paid access and package publishing |
| [BENCHMARK_AMTHE.md](BENCHMARK_AMTHE.md) | FR | the format benchmark and how to take part |
| [BENCHMARK_ARBRE_V2.md](BENCHMARK_ARBRE_V2.md) | FR | the indented tree, version 2, against JSON, TOON, CSV, MessagePack, CBOR and others: tokens, bytes and reading |
| [ARTICLE_DRAFT.md](ARTICLE_DRAFT.md), [ANNOUNCEMENT.md](ANNOUNCEMENT.md) | EN, FR | drafts for presenting the project |

## History

Kept for reference; measurements in them predate the current code.
[HISTORIQUE_README_v5_1.md](HISTORIQUE_README_v5_1.md),
[CASTLE_ENCODING_SPEC.md](CASTLE_ENCODING_SPEC.md),
[COUCHE5_SPECIFICATION.md](COUCHE5_SPECIFICATION.md),
[WAI_CASTLE_ARCHITECTURE.md](WAI_CASTLE_ARCHITECTURE.md),
[WAI_SPECIFICATION_v5_1_COMPLETE.md](WAI_SPECIFICATION_v5_1_COMPLETE.md),
[WAI_V5_1_VERIFICATION_COMPLETE_2026-09-14.md](WAI_V5_1_VERIFICATION_COMPLETE_2026-09-14.md).
