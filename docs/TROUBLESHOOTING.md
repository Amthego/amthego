# Troubleshooting

Find the message you got. Each entry quotes the real text, says why it
happens and what to do. Codes in `snake_case` are stable: they are part of
the protocol (spec section 11), so you can match on them in code.

- [Installing and starting](#installing-and-starting)
- [Why was my action refused?](#why-was-my-action-refused)
- [The guard refused a token](#the-guard-refused-a-token)
- [Messages and signatures](#messages-and-signatures)
- [REST API](#rest-api)
- [MCP proxy and Claude Code](#mcp-proxy-and-claude-code)

## Installing and starting

**`AMTHE server not found, and no published server for <system> <machine>`**
Your platform has no prebuilt server (published: Linux x86_64 and arm64,
macOS arm64 and Intel, Windows x86_64). Build it from the repository, then
point to it:

```bash
cargo build --release --bin amthe_parser
export AMTHE_BINARY=$PWD/target/release/amthe_parser
```

**`... checksum <x> differs from SHA256SUMS (<y>)`** The download is not the
file the release published. Nothing was installed. Retry; if it happens
again, do not work around it: report it.

**`... not found (release not yet published for this version?)`** The
package is newer than its server release, which happens for a few minutes
after a release. Retry later, or set `AMTHE_SERVER_VERSION` to the previous
version.

**`download disabled (AMTHE_NO_DOWNLOAD)`** You asked for no download. Set
`AMTHE_BINARY` to a server you already have.

**`the AMTHE server stopped (code N); see .amthego/server.log`** The last
lines of `server.log` say why. Most often the database in `.amthego/data/`
was edited by hand: the server refuses to start on an audit chain that no
longer verifies. That refusal is the point. Keep the folder for
investigation, and start elsewhere (`home=`) or with `reset=True`.

**`rule on line N cannot be read: '...' (...)`** A rule does not have the
expected form. The message names your line:

<!-- doctest: troubleshooting-rules -->
```python
import amthego, amthe_compact

try:
    amthego.start("""
        MAY pay_invoice <=500 total<=2000 window=86400
        MAY refund_order under 100
    """)
except amthe_compact.CompactError as e:
    print(str(e).split(" (")[0])
```

<!-- doctest-output: troubleshooting-rules -->
```text
rule on line 3 cannot be read: 'MAY refund_order under 100'
```

A rule is `[agent] MAY|MUST_NOT <action>` then conditions: `<=500`
(per call), `>100`, `total<=2000 window=86400` (over 24 hours),
`total_per=<argument>` (per payee, all agents together),
`total_scope=all` (one budget for everyone), `count_at_most=20
count_window_secs=3600` (calls per hour). All of them:
[PLAFONDS_CUMULES_SPEC.md](PLAFONDS_CUMULES_SPEC.md).

**`rules refused by the server: <reason>`** The rule reads fine but the
server will not accept it, for example `total_per` without a `total`. The
reason comes from the server's own validation (spec 6.7).

**`RulesChanged: the rules differ from those already in .../data`**
`start()` will not put new rules next to old ones that would stay in force.
`amthego.start(rules, reset=True)` starts from an empty database: totals and
counters restart too. For rules that change often, run a separate server
and use `amthe policy apply`.

**`SplitRisk: <action>: a per-call cap with no cumulative cap or quota`** A
warning, not an error: with only `<=500`, two hundred calls of 499 all pass.
Add `total<=... window=...` or use `amthego.limits(..., per_day=...)`.

## Why was my action refused?

`amthego.Denied` (Python), `ActionDenied` (TypeScript, Java), or the text
`Refused by Amthego: action "...", reason ...` that a model receives. The
reason is in `e.reason`. With `forbidden` and `conditions_not_met`, the rule
itself, as written, is in `e.rule_text` (`ruleText` in TypeScript and Java,
`RuleText` in Go; server 0.2.16 and later), and the model reads it too:
`..., rule "MAY pay_invoice <=500 total<=2000 window=86400"`. `e.rule` holds
only the modality (`MUST_NOT`).

| Reason | Meaning | What to do |
|---|---|---|
| `default_deny_no_explicit_permission` | no rule allows this action | add a `MAY` rule, if the agent should do it |
| `conditions_not_met` | a `MAY` rule exists, but this call is outside it: per-call cap, total over the window, count | expected for a call over the limit; raise the limit only if the limit is wrong |
| `forbidden` | a `MUST_NOT` rule matches (for example `total_per`) | expected; `e.rule_text` names the rule |
| `emergency_stop` | an emergency stop covers this agent or action | `amthe stop <scope> --off` when the incident is over |
| `approval_required`, `approval_pending`, `approval_waiting` | the action waits for a person's signed approval. Python raises `amthego.ApprovalRequired` (a `Denied`), with `approval_id` | give `approval_id` to the approver (`amthe approve`), then retry with it |
| `replay` | the same signed request was sent twice | send a new `request_id` for each request |
| `already_executed`, `execution_unknown` | this `request_id` already has a receipt | never reuse a `request_id` |
| `missing_or_invalid_action` | the action name is not 1 to 128 of `A-Z a-z 0-9 _ . -` | rename the action |
| `governed_no_policy` | the action is governed but no policy is published | publish the rules |
| `external_denied`, `decider_unavailable` | the external decider (OPA, Cedar) said no, or did not answer | check the decider |
| `mandate_expired`, `mandate_used_up`, `mandate_revoked`, ... | the human mandate the call relies on no longer covers it | issue a new mandate |

Refusals made on the client, before or after the server:

| Reason | Meaning |
|---|---|
| `amthe_indisponible:<error>` | the server could not be reached. Refused, never allowed. |
| `jeton_invalide:<guard reason>` | the server allowed it, but the token did not pass the local guard (next section) |
| `arguments_illisibles`, `bad_args` | the arguments are not a JSON object |
| `agent_non_enregistre` | the agent could not register with the server, for example because another key already holds its name |
| `jeton_refuse:<guard reason>` | the agent's own check of the token it received failed |

When the server is not running, every guarded call is refused:

<!-- doctest: troubleshooting-down -->
```python
import amthego

gate = amthego.start("MAY pay_invoice <=500 total<=2000 window=86400")

@gate.guard(amount_arg="amount")
def pay_invoice(supplier_id: str, amount: float):
    return "paid"

gate.stop()
try:
    pay_invoice("acme", 10)
except amthego.Denied as e:
    print(e.reason.split(":")[0])
```

<!-- doctest-output: troubleshooting-down -->
```text
amthe_indisponible
```

**The refusal says only `forbidden` or `conditions_not_met`: which rule?**
The answer carries the modality, not the rule text. Look at the rules for
that action: `amthe policy show <agent>` on a separate server, or the rules
you passed to `start()`. `gate.dashboard()` lists every decision with its
reason.

## The guard refused a token

The system that runs the action (`AmtheGuard`, in any language) raises
`Unauthorized` with one of these. Each means the action did not run.

| Reason | Meaning |
|---|---|
| `no_token`, `bad_token` | no token, or not a readable token |
| `bad_signature` | not signed by the server key the guard trusts. Check the guard loads the right `amthe_adn.db.server_key.pub` |
| `wrong_action`, `wrong_agent`, `wrong_amount`, `missing_amount` | the token is for another action, agent or amount |
| `wrong_args`, `unbound_args`, `unbound_token` | the arguments differ from those the token was issued for, or the token is not bound to arguments |
| `proof_required`, `bad_proof` | the call does not carry the agent's own proof, so a stolen token is useless |
| `expired`, `not_yet_valid` | outside the token's time window (about a minute): check the clocks |
| `already_used` | single use. A second guard sees it only with `online=` or a shared `replay_db=` |
| `snapshot_malformed`, `snapshot_not_checked` | a resolved value (`resolve=`) was missing or not checked |

## Messages and signatures

Answers with `META [status=error]` (spec section 10):

| `purpose` / `reason` | Meaning |
|---|---|
| `signature_rejected` / `signature_invalid` | the message changed after it was signed, or the signature is wrong |
| `signature_rejected` / `public_key_mismatch` | another key speaks for a registered agent |
| `signature_rejected` / `missing_signature_for_registered_agent` | unsigned message from a registered agent |
| `validation_error` | a required field is missing; `errors=` lists the codes |
| `parse_error` | unreadable message; `details=` says where |
| `policy_rejected` | a rule is badly written (spec 6.7) |
| `stale_policy` | `policy_seq` is not newer than the last accepted |

A signature that fails only for some values: values with `\ | , =` or line
breaks are escaped before signing since 2026-12-02 (spec section 4). Update
the client, and check your port against `conformance/vectors.json`.

**`token_status` answers `proof_required`.** A request with `consume=true`
must carry `token_proof`, the SHA-256 of the token's `authorization` (spec
7.6). The guards of the five SDKs do it; a hand-written client must too.

## REST API

| Answer | Meaning |
|---|---|
| `401 {"error": "jeton_requis"}` | the route needs `Authorization: Bearer <token>`, from `amthe_adn.db.rest_token` next to the database |
| `400 {"error": "message_refuse", "detail": ...}` | the JSON cannot be carried as an AMTHE message: unknown field, a value that is not a string (`"80"`, not `80`), a quote or line break in a value |
| `400` plain text `Failed to parse the request body as JSON` | the body is not JSON |
| `415` | missing `Content-Type: application/json` |
| `502 {"error": "relais_impossible"}` | the server's TCP listener did not answer |

All routes and answers: [openapi.yaml](openapi.yaml).

## MCP proxy and Claude Code

| JSON-RPC error | Meaning |
|---|---|
| result with `isError: true`, text `Refused by Amthego: tool ...` | the server refused this tool call; the model reads why |
| `-32001` `Refused by Amthego: method ...` | another method with effects (`resources/read`...) was refused; `--pass-method` lets one through |
| `-32602` | `params` or `arguments` is not an object |
| `-32700` | invalid JSON, duplicate keys, `NaN` |
| `-32600` | empty batch |

**The Claude Code hook refuses every call.** The rules file or the counts
changed during the session: the hook pins them at install, so a model that
rewrites its own rules gets nothing. Run `amthe-claude-hook install` again,
then restart Claude Code.

**Still stuck?** Ask in
[Discussions](https://github.com/oliviergoyette30-commits/amthego/discussions/89)
with the message, `server.log`, and what you ran.
