// Usage unique sur disque (2026-12-22), comme le garde Go : avec `replayDir`
// (AMTHE_REPLAY_DIR), un jeton ne s'execute qu'une fois, meme dans plusieurs
// processus ou apres un redemarrage. AMTHE_GUARD_ONLINE active le mode en ligne.
import { test } from "node:test";
import assert from "node:assert/strict";
import { sign } from "node:crypto";
import { spawn } from "node:child_process";
import { mkdtempSync, readdirSync, writeFileSync, chmodSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { generatePrivateKey, publicHex } from "../src/signing.js";
import { AmtheGuard, Unauthorized, tokenMessage, onlineFromEnv, encodeToken, type AuthorizationToken } from "../src/index.js";

const server = generatePrivateKey();
const serverHex = publicHex(server);
const opts = { requireProof: false, requireArgs: false };

function token(fields: Partial<AuthorizationToken> = {}): AuthorizationToken {
  const now = Math.floor(Date.now() / 1000);
  const t: AuthorizationToken = { agent: "bot", action: "pay", request_id: "r1", issued_at: now, expires_at: now + 60,
    audit_hash: "sha256:" + "0".repeat(64), signature: "", amount: null, agent_key: null, ...fields };
  return { ...t, signature: sign(null, tokenMessage(t), server).toString("hex") };
}
const dir = () => mkdtempSync(join(tmpdir(), "amthe_replay_"));
const reason = async (p: Promise<unknown>) => { try { await p; return "ok"; } catch (e) { return (e as Unauthorized).reason; } };

test("un redemarrage du garde n'oublie plus les jetons deja executes", async () => {
  const d = dir();
  const t = token();
  assert.equal(await reason(new AmtheGuard(serverHex, { ...opts, replayDir: d }).run(t, "pay", () => 1)), "ok");
  // Nouveau garde = processus redemarre : la memoire en processus est vide.
  assert.equal(await reason(new AmtheGuard(serverHex, { ...opts, replayDir: d }).run(t, "pay", () => 1)), "already_used");
  // Sans repertoire, le meme cas passait : c'est l'ecart corrige.
  assert.equal(await reason(new AmtheGuard(serverHex, { ...opts, replayDir: "" }).run(t, "pay", () => 1)), "ok");
  assert.equal(readdirSync(d).filter((n) => /^[0-9a-f]{64}$/.test(n)).length, 1);
});

test("forget efface aussi l'etape sur disque ; une memoire echue est reprise", async () => {
  const d = dir();
  let now = Date.now() / 1000;
  const g = new AmtheGuard(serverHex, { ...opts, replayDir: d, clock: () => now, stepMemory: 0 });
  const t = token();
  await g.run(t, "pay", () => 1);
  g.forget("bot", "r1");
  assert.deepEqual(readdirSync(d).filter((n) => /^[0-9a-f]{64}$/.test(n)), []);
  await new AmtheGuard(serverHex, { ...opts, replayDir: d, stepMemory: 0 }).run(t, "pay", () => 1);
  // Bien apres l'expiration, un nouveau jeton pour la meme etape reprend le fichier echu.
  now += 3600;
  const later = token({ issued_at: Math.floor(now), expires_at: Math.floor(now) + 60 });
  assert.equal(await reason(new AmtheGuard(serverHex, { ...opts, replayDir: d, clock: () => now, stepMemory: 0 }).run(later, "pay", () => 1)), "ok");
});

test("un repertoire inutilisable ferme le garde (replay_store_unavailable)", async () => {
  const d = dir();
  const file = join(d, "pas_un_dossier");
  writeFileSync(file, "x");
  let ran = false;
  assert.equal(await reason(new AmtheGuard(serverHex, { ...opts, replayDir: join(file, "sous") }).run(token(), "pay", () => { ran = true; })),
    "replay_store_unavailable");
  if (process.getuid?.() !== 0) {
    const ro = dir();
    chmodSync(ro, 0o500);
    assert.equal(await reason(new AmtheGuard(serverHex, { ...opts, replayDir: ro }).run(token(), "pay", () => { ran = true; })),
      "replay_store_unavailable");
  }
  assert.equal(ran, false);
});

test("AMTHE_REPLAY_DIR et AMTHE_GUARD_ONLINE se reglent par l'environnement", async () => {
  const d = dir();
  const before = { ...process.env };
  try {
    process.env.AMTHE_REPLAY_DIR = d;
    const t = token();
    await new AmtheGuard(serverHex, opts).run(t, "pay", () => 1);
    assert.equal(await reason(new AmtheGuard(serverHex, opts).run(t, "pay", () => 1)), "already_used");
    // En ligne vers un port ou rien n'ecoute : ferme, l'action ne tourne pas.
    process.env.AMTHE_GUARD_ONLINE = "127.0.0.1:1";
    let ran = false;
    assert.equal(await reason(new AmtheGuard(serverHex, { ...opts, replayDir: "" }).run(token({ request_id: "r2" }), "pay", () => { ran = true; })),
      "status_unavailable");
    assert.equal(ran, false);
  } finally {
    process.env = before;
  }
  assert.deepEqual(onlineFromEnv("10.0.0.5:6200"), { host: "10.0.0.5", port: 6200 });
  assert.deepEqual(onlineFromEnv("6200"), { host: "127.0.0.1", port: 6200 });
  assert.deepEqual(onlineFromEnv(":6200"), { host: "127.0.0.1", port: 6200 });
  assert.equal(onlineFromEnv(""), undefined);
  for (const bad of ["host:abc", "host:0", "host:70000", "host:"]) {
    assert.equal(onlineFromEnv(bad)?.host, "invalid-AMTHE_GUARD_ONLINE.invalid", bad);
  }
});

test("8 processus, le meme jeton en meme temps : une seule execution", async () => {
  const d = dir();
  const index = fileURLToPath(new URL("../src/index.js", import.meta.url));
  const script = `
    import { AmtheGuard, decodeToken } from ${JSON.stringify(index)};
    const g = new AmtheGuard(process.argv[1], { requireProof: false, requireArgs: false, replayDir: process.argv[2] });
    try { await g.run(decodeToken(process.argv[3]), "pay", () => {}); console.log("ran"); }
    catch (e) { console.log(e.reason ?? String(e)); }`;
  const enc = encodeToken(token({ request_id: "concurrent" }));
  const outs = await Promise.all(Array.from({ length: 8 }, () => new Promise<string>((resolve) => {
    const p = spawn(process.execPath, ["--input-type=module", "-e", script, serverHex, d, enc]);
    let out = "";
    p.stdout.on("data", (b) => (out += b));
    p.on("close", () => resolve(out.trim()));
  })));
  assert.deepEqual(outs.filter((o) => o === "ran").length, 1, outs.join(","));
  assert.ok(outs.every((o) => o === "ran" || o === "already_used"), outs.join(","));
});
