// Horloge manipulee (2026-12-22, menace T6) : un jeton ne s'execute jamais deux
// fois, et une horloge revenue en arriere apres un jeton accepte est refusee
// (`clock_went_back`), en memoire comme dans `replayDir` (fichier `clock`,
// partage avec les gardes Go et Java).
import { test } from "node:test";
import assert from "node:assert/strict";
import { sign } from "node:crypto";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { generatePrivateKey, publicHex } from "../src/signing.js";
import { AmtheGuard, Unauthorized, tokenMessage, type AuthorizationToken } from "../src/index.js";

const server = generatePrivateKey();
const serverHex = publicHex(server);
const DAY = 86400;

function token(rid: string, issued: number): AuthorizationToken {
  const t: AuthorizationToken = { agent: "bot", action: "pay", request_id: rid, issued_at: issued, expires_at: issued + 60,
    audit_hash: "sha256:" + "0".repeat(64), signature: "", amount: null, agent_key: null };
  return { ...t, signature: sign(null, tokenMessage(t), server).toString("hex") };
}
const clock = { now: 0 };
const guard = (replayDir = "") =>
  new AmtheGuard(serverHex, { requireProof: false, requireArgs: false, skew: 5, clock: () => clock.now, replayDir });
const verdict = async (g: AmtheGuard, t: AuthorizationToken) => {
  try { await g.run(t, "pay", () => 1); return "ok"; } catch (e) { return (e as Unauthorized).reason; }
};

test("horloge en avance ou en retard : ferme", async () => {
  clock.now = 1066;
  assert.equal(await verdict(guard(), token("r", 1000)), "expired");
  clock.now = 994;
  assert.equal(await verdict(guard(), token("r", 1000)), "not_yet_valid");
  clock.now = 995;
  assert.equal(await verdict(guard(), token("r", 1000)), "ok");
});

test("un jeton execute reste refuse quand l'horloge recule", async () => {
  const g = guard();
  clock.now = 1050;
  assert.equal(await verdict(g, token("A", 1000)), "ok");
  clock.now = 1046;
  assert.equal(await verdict(g, token("A", 1000)), "already_used");
  assert.equal(await verdict(g, token("B", 1000)), "ok");
});

test("apres un saut en avant, une horloge revenue en arriere est refusee, en memoire et sur disque", async () => {
  const d = mkdtempSync(join(tmpdir(), "amthe_clock_"));
  const g = guard(d);
  clock.now = 1010;
  assert.equal(await verdict(g, token("A", 1000)), "ok");
  const far = 1010 + 2 * DAY;
  clock.now = far;
  assert.equal(await verdict(g, token("F", far - 10)), "ok");
  assert.equal(readFileSync(join(d, "clock"), "utf8"), String(far));
  clock.now = 1020;
  assert.equal(await verdict(g, token("C", 1000)), "clock_went_back");
  assert.equal(await verdict(guard(d), token("C", 1000)), "clock_went_back"); // un autre processus
  assert.equal(await verdict(guard(), token("C", 1000)), "ok"); // limite : sans memoire, rien ne sait l'heure
});

test("reculer l'horloge pour executer un vieux jeton jamais utilise est refuse", async () => {
  const d = mkdtempSync(join(tmpdir(), "amthe_clock_"));
  clock.now = 5000;
  assert.equal(await verdict(guard(d), token("now", 4990)), "ok");
  clock.now = 1010;
  assert.equal(await verdict(guard(d), token("captured", 1000)), "clock_went_back");
});

test("un fichier clock illisible ferme le garde", async () => {
  const d = mkdtempSync(join(tmpdir(), "amthe_clock_"));
  writeFileSync(join(d, "clock"), "-1");
  clock.now = 1010;
  assert.equal(await verdict(guard(d), token("A", 1000)), "replay_store_unavailable");
});

test("une horloge qui saute pendant une execution n'execute jamais un jeton deux fois", async () => {
  // 2026-12-22 : l'heure change entre la verification du jeton et son
  // inscription (deux jours en arriere, en avant, ou un aller-retour).
  for (const jumps of [[1010, 1010 - 2 * DAY], [1010, 1010 + 2 * DAY], [1010, 900, 1010]]) {
    for (const dir of ["", mkdtempSync(join(tmpdir(), "amthe_jump_"))]) {
      const seq = [...jumps];
      const jumpy = () => (seq.length > 1 ? seq.shift()! : seq[0]);
      let runs = 0;
      const t = token("move", 1000);
      const g = new AmtheGuard(serverHex, { requireProof: false, requireArgs: false, skew: 5, clock: jumpy, replayDir: dir });
      for (let i = 0; i < 3; i++) await g.run(t, "pay", () => runs++).catch(() => undefined);
      if (dir) {
        clock.now = 1010;
        for (let i = 0; i < 3; i++) await guard(dir).run(t, "pay", () => runs++).catch(() => undefined);
      }
      assert.ok(runs <= 1, `${jumps} ${dir ? "dir" : "mem"} : ${runs} executions`);
    }
  }
});
