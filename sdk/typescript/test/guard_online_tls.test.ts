// Red team 2026-12-22, suite : le garde en ligne derriere TLS (AMTHE_TLS_CA_PATH),
// face au meme faux serveur. Reponse honnete : valid. Autre nom que celui du
// certificat, ou garde en clair face au serveur TLS : refus. Serveur TLS qui
// envoie un octet en clair toutes les 100 ms (drip), ou dont la reponse signee
// part chiffree octet par octet (slow_record, par un relais) : refus dans le
// delai. Certificats faits par openssl ; saute sans openssl.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer as createTcp, connect, type Socket } from "node:net";
import { createServer as createTls, type TLSSocket } from "node:tls";
import { sign } from "node:crypto";
import { generatePrivateKey, publicHex } from "../src/signing.js";
import { AmtheGuard, type AuthorizationToken } from "../src/index.js";

let dir = "";
let skip: string | false = false;
try {
  execFileSync("openssl", ["version"], { stdio: "ignore" });
} catch {
  skip = "openssl requis";
}
const key = generatePrivateKey();
const ssl = (...a: string[]) => execFileSync("openssl", a, { cwd: dir, stdio: "ignore" });

before(() => {
  if (skip) return;
  dir = mkdtempSync(join(tmpdir(), "amthe_tls_hostile_"));
  ssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2", "-subj", "/CN=test ca",
    "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", "ca.key", "-out", "ca.pem");
  ssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-subj", "/CN=localhost", "-keyout", "srv.key", "-out", "srv.csr");
  writeFileSync(join(dir, "srv.ext"), "subjectAltName=DNS:localhost\nauthorityKeyIdentifier=keyid\n");
  ssl("x509", "-req", "-in", "srv.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "2", "-out", "srv.pem",
    "-extfile", "srv.ext");
});

const socks = new Set<Socket>();
after(() => { for (const s of socks) s.destroy(); });

function reply(c: TLSSocket, buf: string, mode: string) {
  const line = buf.split("\n").find((l) => l.startsWith("INTENT_PAYLOAD [")) ?? "";
  const req: Record<string, string> = {};
  for (const p of line.slice(16, -1).split(", ")) { const i = p.indexOf("="); if (i > 0) req[p.slice(0, i)] = p.slice(i + 1); }
  if (mode === "drip") {
    const t = setInterval(() => { if (c.destroyed) clearInterval(t); else c.write("x"); }, 100);
    c.on("close", () => clearInterval(t));
    return;
  }
  const checked = "2026-12-22T00:00:00Z";
  const msg = `amthe-token-status-v1\naudit_hash=${req.audit_hash}\nstatus=valid\nnonce=${req.nonce}\nchecked_at=${checked}\nconsume=true`;
  c.end(`INTENT_PAYLOAD [purpose=token_status, sender=server, audit_hash=${req.audit_hash}, nonce=${req.nonce}, status=valid, ` +
    `checked_at=${checked}, consume=true, signature=${sign(null, Buffer.from(msg), key).toString("hex")}]\n---END---\n`);
}

async function listen(srv: { listen: (p: number, h: string, cb: () => void) => unknown; address: () => unknown }): Promise<number> {
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return (srv.address() as { port: number }).port;
}

/** Un serveur TLS ; avec `slow`, un relais devant lui envoie ses octets un par un, toutes les 100 ms. */
async function tlsServer(mode: string): Promise<{ port: number; close: () => void }> {
  const srv = createTls({ key: readFileSync(join(dir, "srv.key")), cert: readFileSync(join(dir, "srv.pem")) }, (c) => {
    socks.add(c);
    c.on("error", () => {});
    let buf = "";
    c.on("data", (d) => { buf += d.toString(); if (buf.includes("---END---")) reply(c, buf, mode); });
  });
  const port = await listen(srv);
  if (mode !== "slow_record") return { port, close: () => srv.close() };
  const relay = createTcp((client) => {
    socks.add(client);
    client.on("error", () => {});
    const up = connect({ host: "127.0.0.1", port });
    socks.add(up);
    up.on("error", () => {});
    client.pipe(up);
    const out: number[] = [];
    up.on("data", (d: Buffer) => out.push(...d));
    const t = setInterval(() => {
      if (client.destroyed) return clearInterval(t);
      const b = out.shift();
      if (b !== undefined) client.write(Buffer.from([b]));
    }, 100);
    client.on("close", () => { clearInterval(t); up.destroy(); });
  });
  const rport = await listen(relay);
  return { port: rport, close: () => { relay.close(); srv.close(); } };
}

const token: AuthorizationToken = { agent: "bot", action: "pay", request_id: "r1", issued_at: 0, expires_at: 0,
  audit_hash: "sha256:" + "ab".repeat(32), signature: "00".repeat(64), amount: null, agent_key: null };

const cases: [string, string, Record<string, string | undefined>][] = [
  ["honest", "valid", {}],
  ["honest", "status_unavailable", { AMTHE_TLS_SERVER_NAME: "example.com" }],
  ["honest", "status_unavailable", { AMTHE_TLS_CA_PATH: undefined }],
  ["drip", "status_unavailable", {}],
  ["slow_record", "status_unavailable", {}],
];

for (const [mode, want, env] of cases) {
  test(`serveur hostile en TLS : ${mode} ${JSON.stringify(env)} -> ${want}`, { skip }, async () => {
    const h = await tlsServer(mode);
    const saved = { ...process.env };
    process.env.AMTHE_TLS_CA_PATH = join(dir, "ca.pem");
    delete process.env.AMTHE_TLS_SERVER_NAME;
    for (const [k, v] of Object.entries(env)) if (v === undefined) delete process.env[k]; else process.env[k] = v;
    try {
      const g = new AmtheGuard(publicHex(key), { online: { host: "127.0.0.1", port: h.port, timeoutMs: 2000 } });
      const start = Date.now();
      const got = await g.liveStatus(token, true);
      // Delai de 2 s : un garde qui attend sans fin depasserait largement 8 s.
      assert.ok(Date.now() - start < 8000, `${mode} : ${got} apres ${Date.now() - start} ms (delai 2 s)`);
      assert.equal(got, want);
    } finally {
      process.env = saved;
      h.close();
    }
  });
}
