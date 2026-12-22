# Red team, 2026-12-22, second round: the new code

Scope: what was added the same day. The online guard over TLS (five SDKs),
the clock jumping during a run (Go, Java, Rust), receipts, ledger, OAuth and
framework guards in Go and Java, policy receipts in Go and Java
(`PublishPolicy` / `publishPolicy`), and the Sigstore check of
`amthego.start()`.

Rules followed: local copy only, test servers started by the tests, no real
key or secret, no change to `main`. A flaw is called confirmed only with a
test that reproduces it.

## Summary

| # | Target | Result |
|---|---|---|
| R1 | Java online guard behind TLS, server sending encrypted bytes one by one | **Confirmed flaw, already fixed.** Without the deadline cut added earlier that day, the guard hung 86 s with a 1 s timeout. With it: refused within the timeout. |
| R2 | TypeScript, Go online guards behind TLS (wrong name, no CA, drip, slow record) | No defect. |
| R3 | Clock jumping two days back, forward, and back and forth between presentations (Go, Java, Rust) | No defect: a token never runs twice. |
| R4 | Forged policy receipts (Go, Java) | No defect. |
| R5 | Forged Sigstore identity for `start()` (Python, TypeScript) | No defect. |
| R6 | Tool guards inside real LangChainGo, LangChain4j, Spring AI | No defect. |

## R1 — Java behind TLS: slow record (confirmed, fixed)

A relay sits between the guard and an honest TLS server. It forwards each
byte the server sends after a 100 ms pause. Each read gets one byte, so a
timeout per read never fires; only a deadline over the whole exchange does.

Proof, `GuardOnlineTlsTest` (case `honest,status_unavailable,,100`):

1. With `Agent.java` as merged: `status_unavailable` within the timeout.
2. Mutation: the cut thread's sleep in `Agent.sendRaw` and `open()` set to
   600,000 ms (as if there were no cut). Same test: **86,067 ms**, then
   failure. A guard with a 1 s timeout blocked the agent for 86 s.
3. `Agent.java` restored; `git diff` empty.

The fix (a daemon thread that closes the socket at the deadline, during
the handshake and the exchange) went in before this proof; the proof shows
it was needed. The same relay with no pause (`-1`) gives `valid`: the
test measures the pause, not the relay.

TypeScript (`guard_online_tls.test.ts`) and Go (`guard_online_tls_test.go`)
pass the same five cases: honest, wrong `AMTHE_TLS_SERVER_NAME`, no CA,
drip, slow record.

## R3 — Clock jumping during a run

Go (`TestClockJumpingDuringARunNeverRunsATokenTwice`), Java
(`aClockThatJumpsDuringARunNeverRunsATokenTwice`), Rust
(`a_clock_that_jumps_between_presentations_never_runs_a_token_twice`). The
token is presented three times, the clock moving each time; then to a second
guard on the same memory. One run at most.

## R4 — Policy receipts (Go, Java)

`VerifyReceipt` / `verifyReceipt` refuse: another server key, another sender,
another `policy_seq`, the receipt of another message, no receipt, a
truncated or altered signature, a changed `audit_hash`. Tests:
`policy_publish_test.go`, `PublishPolicyRedTeamTest.java`. Live: a two-author
rule published by each author, then required evidence end to end (missing,
wrong source, mismatch naming `evidence:invoice.amount`, allowed, voided).

## R5 — Sigstore identity

The identity `cosign` is given is anchored on both ends and escapes the
version. Refused: another owner (`mallory/amthego`), another workflow, a
branch instead of a tag, `v9.9.90` for `v9.9.9`. A signed-era release
(≥ 0.2.18) without a signature is refused unless `AMTHE_SIGSTORE=off`.
Limit: tested with a stand-in `cosign`; never run on a real signed release.

## R6 — Real frameworks

`sdk/go/integration/langchaingo` (one-shot agent with LangChainGo's fake
model) and `sdk/java/integration` (an `AiServices` with a scripted
`ChatModel`, and Spring AI's `DefaultToolCallingManager`). Allowed: the tool
runs once with the canonical arguments. Over the cap: it does not run, and the
model gets `Refused by Amthego: ... conditions_not_met` as the tool result.
Both run in CI.

## Not done

- Sigstore on a real release (needs a signed release).
- A real model choosing the arguments (the tests script the model).
