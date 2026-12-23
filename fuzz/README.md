# Fuzzing

Each target feeds random input, guided by coverage, to a part of Amthego that
reads what a third party sends. Each one checks a **property**, not only that
nothing crashes.

| Target | What it reads | Property checked |
|---|---|---|
| `parse_message` | an AMTHE message as text | a message that parses comes back with the same intent, meta and relations after JSON and back |
| `json_message` | an AMTHE message as JSON | an accepted message parses again to the same fields |
| `token_fields` | a signed token with fields changed | the guard accepts the token only as it was signed |
| `token_message` | any token fields | the signed text gives back one set of fields, and one only |
| `canonical_args` | action arguments (JSON) | the canonical form is stable when read again |
| `parse_args` | an argument body (bytes) | the strict reader accepts only what `serde_json` reads the same way, and its canonical form reads back to the same canonical form |
| `policy_expr` | a `when` condition | parsing and type checking end without a panic |
| `rule_conditions` | rule attributes | the rule text shown in a refusal stays on one line, with no separator |
| `sql_translate` | SQL in the SQLite dialect (`db::pg`, feature `postgres`) | splitting and translating never crash, quoted strings come out unchanged and in order, and no `?` is left outside them |

## Run

You need the nightly toolchain and `cargo-fuzz`:

```
rustup toolchain install nightly
cargo install cargo-fuzz --locked
cd fuzz
cargo +nightly fuzz run token_message -- -max_total_time=300
cargo +nightly fuzz run token_fields -- -dict=token_fields.dict -max_total_time=300
```

A failure writes its input to `fuzz/artifacts/<target>/`. Replay it with
`cargo +nightly fuzz run <target> fuzz/artifacts/<target>/<file>`.

CI runs each target for 60 seconds on every push to `main` and once a week
(`.github/workflows/fuzz.yml`). To run it longer, use the workflow's
**Run workflow** button with a number of seconds.

Long run, 2026-12-22: `parse_args` ran for one hour (3,601 s, 23,916,224
inputs, about 6,600 per second, 2,830 edges covered, 3,495 corpus entries,
peak memory 646 MB). No crash and no property failure: `fuzz/artifacts/parse_args/`
stayed empty.

Long run, 2026-12-22: `token_fields` ran for one hour (3,601 s, 13,521,918
inputs, about 3,750 per second, 1,869 edges covered, 323 corpus entries,
peak memory 540 MB). No crash and no property failure:
`fuzz/artifacts/token_fields/` stayed empty.

Long run, 2026-12-23: `sql_translate` ran for one hour after its fix
(3,601 s, 5,071,611 inputs, about 1,400 per second, 7,636 edges covered,
3,308 corpus entries, peak memory 642 MB). No crash and no property
failure: `fuzz/artifacts/sql_translate/` stayed empty.

## Found so far

Each finding below was fixed, with a test in every language it touched
(Rust, Python, TypeScript, Go, Java).

- **2026-12-23, `sql_translate`, in under 5 minutes.** A numbered parameter
  above the largest integer (`?18446744073709551615`) followed by `?` made
  the parameter counter overflow: a panic in a debug build. The SQL
  translated is the server's own, never a client's, so no request could
  reach it. Parameters are now numbered 1 to 65,535 (PostgreSQL's limit);
  anything else is an error. Test `placeholder_numbers_are_bounded`.

- **2026-12-19, `canonical_args`.** The input `8e18` was read as a float and
  written as `8000000000000000000`. Read again, that is an integer above 2^53,
  which is refused. Same arguments, two answers. Now any number above 2^53 is
  refused however it is written (spec section 7.8).
- **2026-12-19, while writing `token_fields`.** The signed token text puts one field on
  each line. A field holding a line break could take the place of the next
  field and keep the same signature. Example: `audit_hash=<h>\namount=80`
  with no `amount` signs like `audit_hash=<h>` followed by `amount=80`. Only a
  guard that allows unbound arguments was exposed; the default settings were
  not. The server never signs such a field. Every guard now answers
  `bad_signature` (spec section 7.3, conformance vector "saut de ligne dans un
  champ").

  It was found by reading the token format, then confirmed by a test.
  `token_fields` did not find it in 370,000 runs: the attack needs two fields
  changed together. So `token_message` was added: it checks the property
  behind it, and with the check turned off it finds the problem in under a
  second.
- **2026-12-19, `canonical_args`.** Rust read some long decimals one bit off:
  `999909999999.0999999999999` gave `999909999999.0999` where Python,
  JavaScript, Go and Java give `999909999999.1`. The same body then had two
  args hashes, and a call was refused as `wrong_args`. This was a refusal,
  not a bypass. `serde_json` now reads floats correctly rounded (feature
  `float_roundtrip`); the shared vectors carry this number.
- **2026-12-22, `parse_args`.** The input `-0` reads as `-0.0`, and its
  canonical form is `0`. So the value read back is not the same value, but
  the canonical form is. This is not a defect: all five SDKs give the same
  hash to `-0`, `-0.0` and `0`. The property was changed to compare canonical
  forms. The shared vectors now carry `-0`.
