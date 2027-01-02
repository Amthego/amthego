# Amthe — Go client

```
go get github.com/oliviergoyette30-commits/amthego/sdk/go@latest
```

```go
import amthe "github.com/oliviergoyette30-commits/amthego/sdk/go"
```

Each release `vX.Y.Z` of the repository is also the module version
`sdk/go/vX.Y.Z` (from 0.2.16), with its documentation on pkg.go.dev. The
module is under Apache-2.0 (`LICENSE` in this folder); the server is not.

A Go client for the Amthe control layer (`docs/AMTHE_CONTROLE_SPEC_v1.md`):
- agent identity (Ed25519, key file `~/.amthe/agent_<name>.key`, shared with
  the Python and TypeScript SDKs; encrypted with `AMTHE_KEY_PASSPHRASE` or
  `AMTHE_KEY_PASSPHRASE_FILE`, as in those SDKs);
- signed `action_request` before acting, with amount, exact arguments,
  key-bound tokens, mandates and policy binding;
- the guard (`Guard`) for the system that executes: signature, action, agent,
  exact amount, arguments, proof, time window, single use, and the live
  check (`Online`, consumed on the server);
- the effective policy (`Policy`), TLS (`AMTHE_TLS_CA_PATH`, mutual TLS).

```go
bot, _ := amthe.NewAgent("agent_support", "")
bot.Register()
args := map[string]any{"order_id": 42, "amount": 80}
tok, err := bot.Authorize("refund_order", amthe.AuthorizeOptions{Amount: "80",
    Args: args, HasArgs: true, BindKey: true})   // *amthe.ActionDenied if refused

guard, _ := amthe.NewGuard(serverPublicKeyHex)   // from amthe_adn.db.server_key.pub, out of band
err = guard.Run(tok, "refund_order", doIt, amthe.CheckOptions{Amount: "80",
    Args: args, HasArgs: true, Proof: bot.Prove(tok, body), Body: body})   // body: the request sent
```

On the executing side, read the request body with `amthe.ParseArgs(body)` and
run the tool with what it returns, the very value the guard hashes
(2026-12-22). It refuses a repeated key, an integer beyond 2^53, a lone UTF-16
surrogate, invalid JSON and more than 100 levels of nesting: `encoding/json`
accepts all of these, and reads some of them differently from the server
(the last of two keys wins, `\ud800` becomes U+FFFD, `9007199254740993`
becomes `...992`).

```go
args, err := amthe.ParseArgs(body)   // *amthe.ArgsError: refuse the call
```

Clock (2026-12-22): once a token has been accepted, a clock sent back further
than `Skew` is refused (`clock_went_back`). The latest accepted time is kept in
`ReplayDir/clock`, shared with the TypeScript and Java guards. After a real
clock incident, fix the clock, wait for tokens to expire, then delete that file.

Single use beyond one process (2026-12-18): by default the guard remembers
used tokens in memory, so another process, or a restart, would accept the same
token again. Set `guard.ReplayDir` (or `AMTHE_REPLAY_DIR`) to a directory to
share it between processes on one machine and keep it across restarts, and
`guard.Online` (or `AMTHE_GUARD_ONLINE=host:port`) to have the server consume
each token, shared by every guard on every machine, and refuse tokens revoked
or under an emergency stop after they were issued.

Tests: `go test ./...` — the conformance vectors (same bytes and verdicts as
Python, TypeScript and Rust), then live tests against
`target/debug/amthe_parser` (skipped if it is not built).

Also here: the local decision engine (`LocalPolicy`, from a signed bundle),
compact Amthe (`Encode`, `EncodeSymbols`, `Decode`, `PolicyToSymbols`;
`agent.PolicyText`, `agent.SendCompact`) and trees (`TreeToRelations`,
`RelationsToTree`, `TreeHash`; `agent.SendTree`, `agent.CommitTree`,
`agent.FetchTree`), with the same texts and hashes as Python.

Approvals, mandates, revocation and the emergency stop: `PendingApprovals`,
`Approve`, `Reject`, `GrantMandate`, `RevokeMandate`, `Sponsor`, `RevokeKey`,
`EnrollKey`, `EmergencyStop`.

The indented tree text: `EncodeTreeIndented`, `DecodeTreeIndented` (with
`Lenient` and expected `Headers`) and `TreeHeaders`, the same text as Python.
Its version 2 (2027-01-02), shorter, for data a model reads
([spec](../../docs/AMTHE_TREE_V2_SPEC_EN.md)): `EncodeTreeV2`, `DecodeTreeV2`,
`IsTreeV2`, `TreeV2Guide`; same texts, readings and refusals as Python.

The polymorphic Amthe (2026-12-21): `EncodeAuto(data, task, forms)` picks
the form (the cheapest in tokens, or the most reliable measured when a model
must `"lire"` or `"ecrire"`) and writes `#amthe <form>` first; `DecodeAuto`
reads it back. Also `ChooseFormat`, `Candidates`, `DataKind`,
`EstimateTokens`, and the forms `complet`, `arbre_ids`, `objets`, `strict`.
Same choice, text and reading as Python on the shared vectors
(`auto_test.go`).

Decision replay (spec 8.2.1): `ReplayDecision(seq, "")` and, in batch,
`ReplayDecisions(fromSeq, ReplayOptions{ToSeq, Agent, Verdict, Limit})`,
paging with `NextSeq`.

The document forms (2026-12-21): `EncodeSerie`, `EncodeGraphe`,
`EncodeConversation`, `EncodeAppels`, `EncodeMatrice`, `EncodeMixte`,
`EncodeChangements`, `EncodeRelationnel`, each with its `Decode...`
(`FormEncoders` / `FormDecoders` by name), and `Diff` / `Apply` (JSON Patch).
Same texts, values and refusals as Python (`formes_test.go`, on the shared
vectors).

Encrypted key files (2026-12-21): `ReadPrivateKeyFile`, `EncryptPrivateKey`,
`DecryptPrivateKey`, the same PEM PKCS#8 as Python, TypeScript and OpenSSL.

## Receipts, ledger, OAuth and tool guards (since 0.2.18)

- `gate.ReportExecution(auditHash, "ok", amthe.ExecutionOptions{...})`: an
  execution receipt, from a system named in `AMTHE_EXECUTORS`.
- `bank.ReportLedger(ref, action, "settled", amthe.LedgerOptions{...})`: a
  ledger entry, from a source named in `AMTHE_LEDGER_SOURCES`. It returns the
  signed verdict (`verified`, `mismatch_amount`, `ghost`...).
- `bot.ExecutionStatus(auditHash, "", serverKey)`: the signed status.
- `bot.AuthorizeOAuth(action, audience, opts)`: the token and an OAuth access
  JWT. An API checks it with `amthe.VerifyAmtheAccessToken`.
  `amthe.VerifyJWT` and `amthe.JwksCache` check the JWTs of an OAuth 2.1
  server (RS256, ES256, EdDSA).
- `amthe.GuardTool(tool, &amthe.ToolGate{Agent: bot, Guard: guard}, opts)`: a
  LangChainGo tool that runs only with a verified token. `amthe.GuardFunc`
  does the same for any tool called with JSON arguments.
