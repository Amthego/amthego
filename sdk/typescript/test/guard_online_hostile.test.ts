// Red team 2026-12-22: the online guard (liveStatus) against a hostile or
// impersonated server. Every answer that is not a fresh, signed, matching
// "valid" is refused, within the configured timeout, whatever the server sends.
// Before, timeoutMs was an idle timeout: one byte every 100 ms held the guard
// forever, and a flood grew its memory without bound.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type Socket } from "node:net";
import { sign } from "node:crypto";
import { generatePrivateKey, publicHex } from "../src/signing.js";
import { AmtheGuard, type AuthorizationToken } from "../src/index.js";

const key = generatePrivateKey();
const other = generatePrivateKey();

function answer(c: Socket, req: Record<string, string>, mode: string) {
  let status = "valid", nonce = req.nonce, hash = req.audit_hash, purpose = "token_status", signer = key;
  let consume = req.consume === "true";
  switch (mode) {
    case "used": status = "used"; break;
    case "bad_signature": signer = other; break;
    case "other_nonce": nonce = "0".repeat(32); break;
    case "other_hash": hash = "sha256:" + "cd".repeat(32); break;
    case "other_purpose": purpose = "token_statuz"; break;
    case "unknown_status": status = "approved"; break;
    case "strip_consume": consume = false; break;
    case "no_end": c.end("INTENT_PAYLOAD [purpose=token_status]\n"); return;
    case "reflect":
      c.end(`INTENT_PAYLOAD [purpose=token_status, audit_hash=${hash}, nonce=${nonce}, consume=true, status=valid]\n---END---\n`);
      return;
    case "drip": {
      const t = setInterval(() => { if (c.destroyed) clearInterval(t); else c.write("x"); }, 100);
      c.on("close", () => clearInterval(t));
      return;
    }
    case "flood": {
      const junk = Buffer.alloc(1 << 16, 65);
      const pump = () => { while (!c.destroyed && c.write(junk)); };
      c.on("drain", pump);
      pump();
      return;
    }
  }
  const checked = "2026-12-22T00:00:00Z";
  const msg = `amthe-token-status-v1\naudit_hash=${hash}\nstatus=${status}\nnonce=${nonce}\nchecked_at=${checked}` + (consume ? "\nconsume=true" : "");
  const sig = sign(null, Buffer.from(msg), signer).toString("hex");
  c.end(`#!AMTHE v5.0.0 MODE=A\nMETA [encoder=server]\nINTENT_PAYLOAD [purpose=${purpose}, sender=server, receiver=amthe_guard, ` +
    `audit_hash=${hash}, nonce=${nonce}, status=${status}, checked_at=${checked}${consume ? ", consume=true" : ""}, signature=${sig}]\n---END---\n`);
}

async function hostile(mode: string): Promise<{ port: number; close: () => void }> {
  const socks = new Set<Socket>();
  const srv = createServer((c) => {
    socks.add(c);
    c.on("error", () => {});
    c.on("close", () => socks.delete(c));
    if (mode === "silent") { c.pause(); return; } // accepts, reads nothing, answers nothing
    let buf = "";
    c.on("data", (d) => {
      buf += d.toString();
      if (!buf.includes("---END---")) return;
      const line = buf.split("\n").find((l) => l.startsWith("INTENT_PAYLOAD [")) ?? "";
      const req: Record<string, string> = {};
      for (const p of line.slice(16, -1).split(", ")) { const i = p.indexOf("="); if (i > 0) req[p.slice(0, i)] = p.slice(i + 1); }
      buf = "";
      answer(c, req, mode);
    });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { port: (srv.address() as { port: number }).port, close: () => { for (const s of socks) s.destroy(); srv.close(); } };
}

const cases: [string, string][] = [
  ["honest", "valid"], ["used", "already_used"], ["bad_signature", "status_unavailable"], ["other_nonce", "status_unavailable"],
  ["other_hash", "status_unavailable"], ["other_purpose", "status_unavailable"], ["unknown_status", "status_unavailable"],
  ["strip_consume", "status_unavailable"], ["no_end", "status_unavailable"], ["reflect", "status_unavailable"],
  ["drip", "status_unavailable"], ["flood", "status_unavailable"], ["silent", "status_unavailable"],
];

for (const [mode, want] of cases) {
  test(`serveur hostile : ${mode} -> ${want}`, async () => {
    const h = await hostile(mode);
    try {
      const g = new AmtheGuard(publicHex(key), { online: { host: "127.0.0.1", port: h.port, timeoutMs: 2000 } });
      const t: AuthorizationToken = { agent: "bot", action: "pay", request_id: "r1", issued_at: 0, expires_at: 0,
        audit_hash: "sha256:" + "ab".repeat(32), signature: "00".repeat(64), amount: null, agent_key: null };
      const start = Date.now();
      const got = await g.liveStatus(t, true);
      // Delai de 2 s : un garde qui attend sans fin depasserait largement 8 s.
      assert.ok(Date.now() - start < 8000, `${mode} : ${got} apres ${Date.now() - start} ms (delai 2 s)`);
      assert.equal(got, want);
    } finally {
      h.close();
    }
  });
}
