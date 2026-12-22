# Security policy

Amthego decides what AI agents may do, so a flaw in it can matter more than
a flaw in most libraries. Thank you for reporting one.

## How to report

**Do not open a public issue for a vulnerability.** Use GitHub's private
report instead: the repository's **Security** tab, then **Report a
vulnerability**. Only the maintainer sees it.

Please include:
- what an attacker can do, and what they need first (a registered agent, a
  stolen key, network access to the server...);
- the steps, ideally a script against `target/debug/amthe_parser`, like the
  live tests in `sdk/python/test_*_live.py`;
- the commit you tested.

You will get an answer within 7 days. A confirmed flaw is fixed in the
open once a fix is ready, with a test that reproduces it, and credited to
you unless you prefer otherwise.

## Scope

In scope: the server (`src/`), the guards, the gate, the MCP and A2A
proxies, the SDKs, the wire format and the signed strings
(`docs/AMTHE_CONTROL_SPEC_v1_EN.md`).

For a planned review, start with [`docs/AUDIT_SCOPE.md`](docs/AUDIT_SCOPE.md):
the invariants to attack and where each is enforced.

Known limits are written down and are not vulnerabilities: see
[`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) (what Amthego blocks and does
not block, threat by threat, and the guarantees of each SDK's guard),
"Still not done" in `AGENTS.md`, and the attack reviews already published
(`docs/RED_TEAM_2026-11-27.md`, `docs/RED_TEAM_2026-12-02.md`,
`docs/RED_TEAM_2026-12-05.md`, `docs/RED_TEAM_2026-12-22.md`,
`docs/RED_TEAM_2026-12-22_CLOCK.md`, `docs/RED_TEAM_2026-12-22_ONLINE.md`).

## Automated checks

- **CodeQL** (`.github/workflows/codeql.yml`) analyzes Rust, Python,
  TypeScript, Go, Java and the workflows themselves on each push, each pull
  request and once a week, with the `security-extended` queries.
- **Fuzzing** (`fuzz/`, `.github/workflows/fuzz.yml`): eight targets on what
  a third party sends (messages, tokens, arguments, rules). Each checks a
  property, not only the absence of a crash. What it found is listed in
  [`fuzz/README.md`](fuzz/README.md).
- **Dependencies**: `cargo audit` in CI; Dependabot keeps the pinned
  third-party actions up to date.

## Verifying a release (from 0.2.18)

Every file attached to a GitHub release (server archives, wheel,
`SHA256SUMS`) carries a Sigstore build provenance attestation, signed with
the identity of the release workflow, not with a key someone keeps.
`SHA256SUMS` also has a keyless cosign signature, `SHA256SUMS.sigstore.json`.
So a checksum file swapped on the release page is detected.

```bash
gh attestation verify amthe_parser-0.2.18-linux-x86_64.tar.gz --repo Amthego/amthego
cosign verify-blob SHA256SUMS --bundle SHA256SUMS.sigstore.json \
  --certificate-identity-regexp '^https://github.com/Amthego/amthego/\.github/workflows/release\.yml@' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
sha256sum -c SHA256SUMS --ignore-missing
```

`amthego.start()` (Python and TypeScript) checks the downloaded server
against `SHA256SUMS`, and checks the Sigstore signature of `SHA256SUMS` with
`cosign` when it is installed. The identity is pinned to the release
workflow of `Amthego/amthego` for the exact tag being installed, so a
signature made by a fork, by another workflow or for another version is
refused. `AMTHE_SIGSTORE` chooses:

| Value | cosign installed | cosign absent |
|---|---|---|
| `auto` (default) | verified, refused if invalid | warning, `SHA256SUMS` only |
| `require` | verified, refused if invalid | refused |
| `off` | not verified | not verified |

From 0.2.18, a release without `SHA256SUMS.sigstore.json` is refused unless
`AMTHE_SIGSTORE=off`. Releases before 0.2.18 are not signed.
