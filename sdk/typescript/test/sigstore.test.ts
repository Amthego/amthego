// Signature Sigstore de SHA256SUMS a l'installation du serveur (2026-12-22),
// comme amthe_bin.py : verifiee par cosign, identite epinglee sur le workflow de
// publication de CE depot pour CE tag ; une version signee sans signature est
// refusee ; sans cosign, `auto` previent et `require` refuse.
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync, chmodSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { checkSigstore, sigstoreIdentity, BinaryError } from "../src/quick.js";

afterEach(() => { delete process.env.AMTHE_SIGSTORE; });

const sums = Buffer.from("ab  amthe_parser-9.9.9-linux-x86_64.tar.gz\n");
const base = "https://github.com/Amthego/amthego/releases/download/v9.9.9";
const bundle = async () => Buffer.from("{}");
const missing = async (u: string): Promise<Buffer> => { throw new BinaryError(`${u} not found`); };

function fakeCosign(code: number): { exe: string; log: string } {
  const d = mkdtempSync(join(tmpdir(), "amthe_fake_cosign_"));
  const exe = join(d, "cosign"), log = join(d, "args");
  writeFileSync(exe, `#!/bin/sh\nprintf '%s\\n' "$@" > ${log}\necho 'refused by fake cosign' >&2\nexit ${code}\n`);
  chmodSync(exe, 0o755);
  return { exe, log };
}

test("cosign verifie la signature, avec l'identite epinglee", async () => {
  const ok = fakeCosign(0);
  await checkSigstore(sums, base, "9.9.9", { fetch: bundle, cosign: ok.exe, quiet: true });
  const args = readFileSync(ok.log, "utf8").trim().split("\n");
  assert.equal(args[0], "verify-blob");
  const ident = args[args.indexOf("--certificate-identity-regexp") + 1];
  assert.equal(ident, sigstoreIdentity("9.9.9"));
  assert.equal(ident, String.raw`^https://github\.com/Amthego/amthego/\.github/workflows/release\.yml@refs/tags/v9\.9\.9$`);
  assert.equal(args[args.indexOf("--certificate-oidc-issuer") + 1], "https://token.actions.githubusercontent.com");
  const re = new RegExp(ident);
  assert.ok(re.test("https://github.com/Amthego/amthego/.github/workflows/release.yml@refs/tags/v9.9.9"));
  for (const other of ["https://github.com/mallory/amthego/.github/workflows/release.yml@refs/tags/v9.9.9",
    "https://github.com/Amthego/amthego/.github/workflows/other.yml@refs/tags/v9.9.9",
    "https://github.com/Amthego/amthego/.github/workflows/release.yml@refs/heads/main",
    "https://github.com/Amthego/amthego/.github/workflows/release.yml@refs/tags/v9.9.90"]) assert.ok(!re.test(other), other);
  const bad = fakeCosign(1);
  await assert.rejects(checkSigstore(sums, base, "9.9.9", { fetch: bundle, cosign: bad.exe, quiet: true }),
    /Sigstore signature of SHA256SUMS refused: refused by fake cosign/);
});

test("version signee sans signature : refusee ; avant 0.2.18 : SHA256SUMS seul, sauf require", async () => {
  await assert.rejects(checkSigstore(sums, base, "9.9.9", { fetch: missing, cosign: null, quiet: true }), /no Sigstore signature/);
  await assert.rejects(checkSigstore(sums, base, "0.2.18", { fetch: missing, cosign: null, quiet: true }), /no Sigstore signature/);
  await checkSigstore(sums, base, "0.2.17", { fetch: missing, cosign: null, quiet: true });
  process.env.AMTHE_SIGSTORE = "require";
  await assert.rejects(checkSigstore(sums, base, "0.2.17", { fetch: missing, cosign: null, quiet: true }), /no Sigstore signature/);
  process.env.AMTHE_SIGSTORE = "off";
  await checkSigstore(sums, base, "9.9.9", { fetch: missing, cosign: null, quiet: true });
});

test("sans cosign : auto previent, require refuse ; valeur inconnue refusee", async () => {
  await checkSigstore(sums, base, "9.9.9", { fetch: bundle, cosign: null, quiet: true });
  process.env.AMTHE_SIGSTORE = "require";
  await assert.rejects(checkSigstore(sums, base, "9.9.9", { fetch: bundle, cosign: null, quiet: true }), /cosign not found/);
  process.env.AMTHE_SIGSTORE = "maybe";
  await assert.rejects(checkSigstore(sums, base, "9.9.9", { fetch: bundle, cosign: null }), /auto, require or off/);
});
