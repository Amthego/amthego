# Amthe — Java client

On Maven Central once its publishing is set up (Java 17+, no runtime dependency):

```xml
<dependency>
  <groupId>io.github.amthego</groupId>
  <artifactId>amthego</artifactId>
  <version>0.2.19</version>
</dependency>
```

Gradle: `implementation("io.github.amthego:amthego:0.2.19")`.
Under Apache-2.0 (`LICENSE` in this folder); the server is not.

A Java 17+ client for the Amthe control layer (`docs/AMTHE_CONTROLE_SPEC_v1.md`),
with no runtime dependency (Ed25519, NFC and TLS come from the JDK):
- agent identity (Ed25519, key file `~/.amthe/agent_<name>.key`, shared with
  the Python, TypeScript and Go SDKs; encrypted with `AMTHE_KEY_PASSPHRASE`
  or `AMTHE_KEY_PASSPHRASE_FILE`, as in those SDKs);
- signed `action_request` before acting, with amount, exact arguments,
  key-bound tokens, mandates and policy binding;
- the guard (`Guard`) for the system that executes: signature, action, agent,
  exact amount, arguments, proof, time window, single use, and the live
  check (`online(host, port)` or `AMTHE_GUARD_ONLINE=host:port`, consumed on
  the server); `guard.replayDir` (or `AMTHE_REPLAY_DIR`, 2026-12-22) keeps
  single use across a restart and across processes of one machine (one file
  created exclusively per step, as in the Go guard); without it, the memory
  is in the process;
- the effective policy (`policy()`), TLS (`AMTHE_TLS_CA_PATH`,
  `AMTHE_TLS_SERVER_NAME`, and for mutual TLS `AMTHE_TLS_CLIENT_CERT_PATH` /
  `AMTHE_TLS_CLIENT_KEY_PATH`, as an environment variable or a system property).

```java
Agent bot = new Agent("agent_support", null);
bot.register();
Map<String, Object> args = Map.of("order_id", 42, "amount", 80);
Token token = bot.authorize("refund_order",
    new Agent.Options().amount("80").args(args).bindKey(true));   // ActionDenied if refused

Guard guard = new Guard(serverPublicKeyHex);   // from amthe_adn.db.server_key.pub, out of band
guard.run(token, "refund_order", () -> doIt(),   // Unauthorized otherwise; body: the request sent
    new Guard.Call().amount("80").args(args).proof(bot.prove(token, body), body));
```

Clock (2026-12-22): once a token has been accepted, a clock sent back further
than `skew` is refused (`clock_went_back`). The latest accepted time is kept in
`replayDir/clock`, shared with the TypeScript and Go guards. After a real clock
incident, fix the clock, wait for tokens to expire, then delete that file.

On the executing side, read the request body with `Json.parseArgs(body)`, or
`new Guard.Call().argsFromBody(body)`, and run the tool with what it returns:
the very value the guard hashes (2026-12-22). It refuses a repeated key, an
integer beyond 2^53 (`Json.parse` reads every number as a `double`, so
`9007199254740993` had the hash of `...992`), a lone UTF-16 surrogate,
invalid UTF-8 or JSON, and more than 100 levels of nesting
(`Json.ArgsException`).

Tests: `mvn test` — the conformance vectors (same bytes and verdicts as
Python, TypeScript, Go and Rust), then live tests against
`target/debug/amthe_parser` (skipped if it is not built), TLS included.

Also here: the local decision engine (`LocalPolicy`, from a signed bundle),
compact Amthe (`Compact.encode`, `encodeSymbols`, `decode`,
`policyToSymbols`; `agent.policyText`, `agent.sendCompact`) and trees
(`Tree.toRelations`, `fromRelations`, `hash`; `agent.sendTree`,
`agent.commitTree`, `agent.fetchTree`), with the same texts and hashes as
Python.

Approvals, mandates, revocation and the emergency stop: `pendingApprovals`,
`approve`, `reject`, `grantMandate`, `revokeMandate`, `sponsor`, `revokeKey`,
`enrollKey`, `emergencyStop` (refusals as `ControlDenied`).

The indented tree text: `TreeIndented.encode`, `decode` (lenient, with
expected headers) and `headers`, the same text as Python. Its version 2
(2027-01-02), shorter, for data a model reads
([spec](../../docs/AMTHE_TREE_V2_SPEC_EN.md)): `TreeV2.encode`, `decode`,
`isTreeV2`, `guide`; same texts, readings and refusals as Python.

The polymorphic Amthe (2026-12-21): `Auto.encodeAuto(data[, task, forms])`
picks the form (the cheapest in tokens, or the most reliable measured when a
model must `"lire"` or `"ecrire"`) and writes `#amthe <form>` first;
`Auto.decodeAuto` reads it back. Also `chooseFormat`, `candidates`,
`dataKind`, `estimateTokens`, and the forms `complet`, `arbre_ids`,
`objets`, `strict`. Same choice, text and reading as Python (`AutoTest`).

Decision replay (spec 8.2.1): `agent.replayDecision(seq, null)` and, in
batch, `agent.replayDecisions(fromSeq, toSeq, agent, verdict, limit)`,
paging with `nextSeq()`.

The document forms (2026-12-21): `Formes.encode(form, data)` and
`Formes.decode(form, text)` for `serie`, `graphe`, `conversation`, `appels`,
`matrice`, `mixte`, `changements` and `relationnel`, and `Formes.diff` /
`Formes.apply` (JSON Patch). Same texts, values and refusals as Python
(`FormesTest`, on the shared vectors).

Encrypted key files and mutual TLS (2026-12-21): `KeyFile.read`, `encrypt`,
`decrypt` (the same PEM PKCS#8 as Python, TypeScript and OpenSSL; prefer
`AMTHE_KEY_PASSPHRASE_FILE` for a non-ASCII passphrase if the JVM does not
run in a UTF-8 locale), and `AMTHE_TLS_CLIENT_CERT_PATH` /
`AMTHE_TLS_CLIENT_KEY_PATH` (PEM key in PKCS#8, SEC1 or PKCS#1).

## Receipts, ledger, OAuth and tool guards (since 0.2.18)

- `gate.reportExecution(auditHash, "ok", result, detail, serverKey)`: an
  execution receipt, from a system named in `AMTHE_EXECUTORS`.
- `bank.reportLedger(ref, action, "settled", auditHash, amount, ...)`: a ledger
  entry, from a source named in `AMTHE_LEDGER_SOURCES`. It returns the signed
  verdict (`verified`, `mismatch_amount`, `ghost`...).
- `bot.executionStatus(auditHash, null, serverKey)`: the signed status.
- `bot.authorizeOAuth(action, audience, options)`: the token and an OAuth
  access JWT. An API checks it with `OAuth.verifyAmtheAccessToken`.
  `OAuth.verifyJwt` and `OAuth.JwksCache` check the JWTs of an OAuth 2.1
  server (RS256, ES256, EdDSA).
- `new ToolGuard(bot, guard).guard("refund_order", "amount", tool)`: a tool
  that takes JSON arguments and runs only with a verified token. Use it in a
  LangChain4j `ToolExecutor` (`(request, memoryId) -> tool.call(request.arguments())`)
  or a Spring AI `ToolCallback`.
