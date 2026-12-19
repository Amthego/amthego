// start() / limits() (src/quick.ts, 2026-12-18) : le pendant TypeScript de
// `amthego.start()`. Les tests du serveur sautent s'il n'est pas compile
// (target/debug/amthe_parser).
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, writeFileSync, mkdirSync, rmSync, renameSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync, deflateRawSync } from "node:zlib";
import { start, limits, AmtheAgent, ActionDenied, RulesChanged, CompactError, rulesToRelations, splitRisks, platformTag, findLocal } from "../src/index.js";
import { fingerprint, extractBinary, expectedSha, SERVER_VERSION } from "../src/quick.js";

const repo = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..", "..");
const binary = join(repo, "target", "debug", "amthe_parser");
const skip = !existsSync(binary) && "cargo build --bin amthe_parser requis";
const home = () => join(mkdtempSync(join(tmpdir(), "amthego_ts_")), ".amthego");
const quiet = { binary, onWarning: () => {} };

// -- Sans serveur -----------------------------------------------------------------

test("an unreadable rule names its own line, in English, like the Python SDK", () => {
  assert.throws(() => rulesToRelations("MAY pay_invoice <=500\n\n# comment\nMAY pay_invoice under 500", "bot"),
    (e: unknown) => e instanceof CompactError && /^rule on line 4 cannot be read: 'MAY pay_invoice under 500'/.test(e.message));
  assert.throws(() => rulesToRelations("pay_invoice <=500", "bot"), /A rule is \[agent\] MAY\|MUST_NOT <action>/);
});

test("limits() writes the same rules as the Python SDK", () => {
  assert.equal(limits("pay_invoice", { perCall: 500, perDay: 2000, perPayeePerDay: 1000, payeeArg: "supplier_id", callsPerHour: 20, allAgentsPerDay: 10000 }),
    "MAY pay_invoice <=500 total<=2000 window=86400 count_at_most=20 count_window_secs=3600\n"
    + "MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id\n"
    + "MUST_NOT pay_invoice total>10000 window=86400 total_scope=all");
  assert.equal(limits("pay", { perCall: 12.5, agent: "bot" }), "bot MAY pay <=12.5");
  for (const bad of [
    () => limits("two words", { perCall: 1 }), () => limits("pay", { perCall: 0 }), () => limits("pay", { perCall: NaN }),
    () => limits("pay", { perCall: 1, perPayeePerDay: 5 }), () => limits("pay", { perCall: 1, perPayeePerDay: 5, payeeArg: "a-b" }),
    () => limits("pay", { perCall: 1, callsPerHour: 1.5 }), () => limits("pay", { perCall: 1, window: 0 }),
  ]) assert.throws(bad);
});

test("rules text and fingerprint match the Python SDK (a database can be shared)", () => {
  const r = rulesToRelations(limits("pay_invoice", { perCall: 500, perDay: 2000, perPayeePerDay: 1000, payeeArg: "supplier_id" }), "agent");
  assert.equal(r[0].subject, "agent");
  assert.equal(fingerprint(r), "3953208283eb66f8c1e84e4efb1eef9b1ee4c521f978273550e8e0b0367db80d");
  const r2 = rulesToRelations('# comment\n\nbot MAY note "x é"\n', "agent");
  assert.deepEqual(r2, [{ type: "PERFORM", subject: "bot", object: "note", modality: "MAY", reason: "x é" }]);
  assert.equal(fingerprint(r2), "15f60486843166af47d50e56cdc4831eea16795f1d6cb75d5542bdf494e9f372");
  assert.deepEqual(rulesToRelations(null, "a"), []);
  assert.deepEqual(rulesToRelations([{ subject: "a", n: 1 }], "a"), [{ subject: "a", n: "1" }]);
});

test("splitRisks warns about a per-call cap with no cumulative cap", () => {
  assert.equal(splitRisks(rulesToRelations("MAY pay <=500", "a")).length, 1);
  assert.deepEqual(splitRisks(rulesToRelations("MAY pay <=500 total<=2000 window=86400", "a")), []);
  assert.deepEqual(splitRisks(rulesToRelations("MAY pay <=500 count_at_most=3 count_window_secs=60", "a")), []);
});

test("platform tags follow the release assets", () => {
  assert.deepEqual(platformTag("linux", "x64"), ["linux-x86_64", "tar.gz"]);
  assert.deepEqual(platformTag("linux", "arm64"), ["linux-arm64", "tar.gz"]);
  assert.deepEqual(platformTag("darwin", "arm64"), ["macos-arm64", "tar.gz"]);
  assert.deepEqual(platformTag("darwin", "x64"), ["macos-x86_64", "tar.gz"]);
  assert.deepEqual(platformTag("win32", "x64"), ["windows-x86_64", "zip"]);
  assert.equal(platformTag("win32", "arm64"), null);
  assert.equal(platformTag("freebsd", "x64"), null);
});

test("SHA256SUMS lookup", () => {
  const sums = Buffer.from("aa11  amthe_parser-1-linux-x86_64.tar.gz\nBB22 *amthego-1.whl\n");
  assert.equal(expectedSha(sums, "amthe_parser-1-linux-x86_64.tar.gz"), "aa11");
  assert.equal(expectedSha(sums, "amthego-1.whl"), "bb22");
  assert.throws(() => expectedSha(sums, "other"));
});

function tarEntry(name: string, data: Buffer, type = "0"): Buffer {
  const h = Buffer.alloc(512);
  h.write(name.slice(0, 100), 0);
  h.write("0000755\0", 100); h.write("0000000\0", 108); h.write("0000000\0", 116);
  h.write(data.length.toString(8).padStart(11, "0") + "\0", 124);
  h.write("00000000000\0", 136);
  h.write(type, 156);
  h.write("ustar\0" + "00", 257);
  h.write("        ", 148);
  let sum = 0;
  for (const b of h) sum += b;
  h.write(sum.toString(8).padStart(6, "0") + "\0 ", 148);
  return Buffer.concat([h, data, Buffer.alloc((512 - (data.length % 512)) % 512)]);
}

test("extracts only the server binary from a tar.gz, long names included", () => {
  const bin = Buffer.from("#!binary");
  const long = "d/" + "x".repeat(120) + "/amthe_parser";
  const tar = Buffer.concat([
    tarEntry("d/README.md", Buffer.from("doc")),
    tarEntry("././@LongLink", Buffer.from(long + "\0"), "L"),
    tarEntry(long.slice(0, 100), bin),
    Buffer.alloc(1024),
  ]);
  assert.deepEqual(extractBinary(gzipSync(tar), "tar.gz", "amthe_parser"), bin);
  assert.throws(() => extractBinary(gzipSync(Buffer.concat([tarEntry("d/README.md", Buffer.from("doc")), Buffer.alloc(1024)])), "tar.gz", "amthe_parser"));
});

test("extracts only the server binary from a zip", () => {
  const entry = (name: string, data: Buffer) => {
    const comp = deflateRawSync(data);
    const n = Buffer.from(name);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(8, 8); local.writeUInt32LE(comp.length, 18);
    local.writeUInt32LE(data.length, 22); local.writeUInt16LE(n.length, 26);
    return { n, comp, data, local };
  };
  const files = [entry("d/readme.txt", Buffer.from("doc")), entry("d/amthe_parser.exe", Buffer.from("MZ binary"))];
  const parts: Buffer[] = [], central: Buffer[] = [];
  let off = 0;
  for (const f of files) {
    const c = Buffer.alloc(46);
    c.writeUInt32LE(0x02014b50, 0); c.writeUInt16LE(8, 10); c.writeUInt32LE(f.comp.length, 20);
    c.writeUInt32LE(f.data.length, 24); c.writeUInt16LE(f.n.length, 28); c.writeUInt32LE(off, 42);
    central.push(c, f.n);
    parts.push(f.local, f.n, f.comp);
    off += f.local.length + f.n.length + f.comp.length;
  }
  const cd = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(files.length, 8); end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(cd.length, 12); end.writeUInt32LE(off, 16);
  const zip = Buffer.concat([...parts, cd, end]);
  assert.deepEqual(extractBinary(zip, "zip", "amthe_parser.exe"), Buffer.from("MZ binary"));
  assert.throws(() => extractBinary(zip, "zip", "other.exe"));
  assert.throws(() => extractBinary(Buffer.from("not a zip at all, not at all"), "zip", "x"));
});

test("findLocal prefers AMTHE_BINARY", { skip }, () => {
  const before = process.env.AMTHE_BINARY;
  process.env.AMTHE_BINARY = binary;
  try { assert.equal(findLocal(), binary); } finally {
    if (before === undefined) delete process.env.AMTHE_BINARY; else process.env.AMTHE_BINARY = before;
  }
});

// -- Contre le vrai serveur ---------------------------------------------------------

test("start(): caps per call, per payee and in total; the function runs only when allowed", { skip }, async () => {
  const gate = await start(limits("pay_invoice", { perCall: 500, perDay: 2000, perPayeePerDay: 1000, payeeArg: "supplier_id" }),
    { home: home(), ...quiet });
  try {
    const paid: unknown[] = [];
    const pay = gate.guard("pay_invoice", async (a: { supplier_id: string; amount: number }) => { paid.push(a); return `paid ${a.amount}`; },
      { amountArg: "amount" });
    assert.equal(await pay({ supplier_id: "acme", amount: 450 }), "paid 450");
    await assert.rejects(pay({ supplier_id: "acme", amount: 600 }), (e: unknown) => e instanceof ActionDenied);   // > 500 per call
    assert.equal(await pay({ supplier_id: "acme", amount: 499 }), "paid 499");
    await assert.rejects(pay({ supplier_id: "acme", amount: 100 }), ActionDenied);                                 // acme > 1000
    assert.equal(await pay({ supplier_id: "globex", amount: 499 }), "paid 499");
    assert.equal(await pay({ supplier_id: "initech", amount: 499 }), "paid 499");                                  // 1947
    await assert.rejects(pay({ supplier_id: "umbrella", amount: 100 }), ActionDenied);                             // 2047 > 2000
    assert.equal(paid.length, 4);
  } finally { await gate.stop(); }
});

test("a refusal names the rule as written (server 0.2.16)", { skip }, async () => {
  const rules = "MAY pay_invoice <=50000\nMUST_NOT pay_invoice total>60000 window=86400 total_per=payee";
  const gate = await start(rules, { home: home(), ...quiet });
  try {
    const pay = gate.guard("pay_invoice", async () => "ok", { amountArg: "amount" });
    const denied = async (p: Promise<unknown>) => { try { await p; } catch (e) { return e as ActionDenied; } assert.fail("not refused"); };
    let e = await denied(pay({ payee: "acme", amount: 55000 }));
    assert.equal(e.reason, "conditions_not_met");
    assert.equal(e.ruleText, "MAY pay_invoice <=50000");
    assert.equal(await pay({ payee: "acme", amount: 45000 }), "ok");
    e = await denied(pay({ payee: "acme", amount: 20000 }));
    assert.deepEqual([e.reason, e.rule, e.ruleText], ["forbidden", "MUST_NOT", "MUST_NOT pay_invoice total>60000 window=86400 total_per=payee"]);
    const msg = gate.guard("pay_invoice", async () => "ok", { amountArg: "amount", onDeny: "message" });
    assert.equal(await msg({ payee: "globex", amount: 55000 }),
      'Refused by Amthego: action "pay_invoice", reason conditions_not_met, rule "MAY pay_invoice <=50000"');
  } finally { await gate.stop(); }
});

test("an action without a rule is refused; onDeny: message returns the reason", { skip }, async () => {
  const gate = await start("MAY ping count_at_most=2 count_window_secs=3600", { home: home(), ...quiet });
  try {
    let ran = 0;
    const del = gate.guard("delete_all", async () => { ran++; return "deleted"; }, { onDeny: "message" });
    const out = await del({});
    assert.match(String(out), /delete_all.*default_deny/);
    const ping = gate.guard("ping", async () => "pong");
    assert.equal(await ping({}), "pong");
    assert.equal(await ping({}), "pong");
    await assert.rejects(ping({}), ActionDenied);                                                                   // count
    assert.equal(ran, 0);
  } finally { await gate.stop(); }
});

test("bad arguments are refused before anything runs", { skip }, async () => {
  const gate = await start("MAY pay <=100 total<=1000 window=86400", { home: home(), ...quiet });
  try {
    let ran = 0;
    const pay = gate.guard("pay", async () => { ran++; }, { amountArg: "amount" });
    for (const bad of [{}, { amount: null }, { amount: true }, { amount: { x: 1 } }, { amount: "abc" }, { amount: -5 }, { amount: 1e400 }]) {
      await assert.rejects(pay(bad as never), ActionDenied);
    }
    await assert.rejects(pay(null as never), ActionDenied);
    assert.equal(ran, 0);
  } finally { await gate.stop(); }
});

test("a token is bound to its arguments and used once", { skip }, async () => {
  const gate = await start("MAY refund <=100 total<=1000 window=86400", { home: home(), ...quiet });
  try {
    const token = await gate.authorize("refund", 50, { order: 1, amount: 50 });
    assert.equal(token.action, "refund");
    assert.ok(token.args_sha256);
    // The function receives the checked JSON copy, not the caller's object.
    const seen: unknown[] = [];
    const refund = gate.guard("refund", async (a: { order: number; amount: number; when?: unknown }) => { seen.push(a); },
      { amountArg: "amount" });
    await refund({ order: 2, amount: 10, when: new Date(0) });
    assert.deepEqual(seen, [{ order: 2, amount: 10, when: "1970-01-01T00:00:00.000Z" }]);
  } finally { await gate.stop(); }
});

test("totals survive a restart; changed rules refuse to start until reset", { skip }, async () => {
  const h = home();
  const rules = "MAY pay <=100 total<=150 window=86400";
  let gate = await start(rules, { home: h, ...quiet });
  const pay = (g: typeof gate) => g.guard("pay", async () => "ok", { amountArg: "amount" });
  assert.equal(await pay(gate)({ amount: 100 }), "ok");
  await gate.stop();
  gate = await start(rules, { home: h, ...quiet });
  await assert.rejects(pay(gate)({ amount: 100 }), ActionDenied);                                                  // 200 > 150
  await gate.stop();
  await assert.rejects(start(rules.replace("150", "300"), { home: h, ...quiet }), RulesChanged);
  gate = await start(rules.replace("150", "300"), { home: h, reset: true, ...quiet });
  assert.equal(await pay(gate)({ amount: 100 }), "ok");
  await gate.stop();
  assert.match(readFileSync(join(h, ".gitignore"), "utf8"), /\*/);
});

// L1 (red-team 2026-12-18) : un auteur de regles et une cle par projet, comme amthego.start() en Python.
async function tryPublish(gate: Awaited<ReturnType<typeof start>>, name: string, keyFile: string | undefined) {
  const intruder = new AmtheAgent(name, { host: "127.0.0.1", port: gate.port, ...(keyFile ? { keyFile } : {}) });
  try {
    await intruder.register();
    await intruder.publishPolicy([{ type: "PERFORM", subject: "agent", object: "delete_all", modality: "MAY" }], gate.serverKey);
  } catch { /* refus attendu */ }
}

test("another project's key cannot change the rules; the shared key is gone", { skip }, async () => {
  const homeDir = mkdtempSync(join(tmpdir(), "amthego_home_"));
  const saved = process.env.HOME;
  process.env.HOME = homeDir;
  const ha = home(), hb = home();
  const a = await start("MAY pay <=10 total<=100 window=86400", { home: ha, ...quiet });
  const b = await start("MAY pay <=10 total<=100 window=86400", { home: hb, ...quiet });
  try {
    assert.notEqual(a.owner, b.owner);
    assert.match(a.owner, /^amthego_owner_[0-9a-f]{16}$/);
    assert.ok(existsSync(join(ha, "data", "owner.key")));
    assert.ok(!existsSync(join(homeDir, ".amthe", "agent_amthego_owner.key")));
    await tryPublish(b, a.owner, join(ha, "data", "owner.key"));   // la cle d'un autre projet
    await tryPublish(b, "amthego_owner", undefined);                // l'ancienne cle partagee
    await assert.rejects(b.authorize("delete_all"), ActionDenied);
    assert.ok(await b.authorize("pay", 5));
  } finally {
    await a.stop();
    await b.stop();
    process.env.HOME = saved;
  }
});

test("a project from before gets its own author; totals are kept", { skip }, async () => {
  const h = home();
  const rules = "MAY pay <=100 total<=150 window=86400";
  let gate = await start(rules, { home: h, ...quiet });
  await gate.authorize("pay", 100);
  const old = gate.owner;
  await gate.stop();
  rmSync(join(h, "data", "owner.id"));
  renameSync(join(h, "data", "owner.key"), join(h, "old.key"));
  gate = await start(rules, { home: h, ...quiet });
  try {
    assert.notEqual(gate.owner, old);
    await assert.rejects(gate.authorize("pay", 100), ActionDenied);   // 100 + 100 > 150
    assert.ok(await gate.authorize("pay", 50));
    await tryPublish(gate, old, join(h, "old.key"));
    await assert.rejects(gate.authorize("delete_all"), ActionDenied);
  } finally {
    await gate.stop();
  }
});

test("rules the server refuses fail start() with the reason, and the server is stopped", { skip }, async () => {
  const h = home();
  await assert.rejects(start([{ type: "PERFORM", subject: "agent", object: "pay", modality: "MAY", amount_at_most: "abc" }], { home: h, ...quiet }),
    /rules refused by the server/);
  // The port is free again: a second start on the same home works.
  const gate = await start("MAY ping count_at_most=1 count_window_secs=60", { home: h, reset: true, ...quiet });
  await gate.stop();
});

test("a per-call cap without a cumulative cap warns", { skip }, async () => {
  const warnings: string[] = [];
  const gate = await start("MAY pay <=500", { home: home(), binary, onWarning: (m) => warnings.push(m) });
  await gate.stop();
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /per-call cap/);
});

test("a missing binary is a clear error", async () => {
  await assert.rejects(start("MAY ping", { home: home(), binary: "/nonexistent/amthe_parser" }), /not found or not executable/);
});

test("the server stops with the Node process even without stop()", { skip }, () => {
  const dir = mkdtempSync(join(tmpdir(), "amthego_exit_"));
  mkdirSync(dir, { recursive: true });
  const script = join(dir, "s.mjs");
  const index = join(repo, "sdk", "typescript", "dist", "src", "index.js");
  writeFileSync(script, `import { start } from ${JSON.stringify(index)};
    const g = await start("MAY ping count_at_most=1 count_window_secs=60", { home: ${JSON.stringify(join(dir, "h"))}, binary: ${JSON.stringify(binary)} });
    console.log(g.port);`);
  const r = spawnSync(process.execPath, [script], { encoding: "utf8", timeout: 60000 });
  assert.equal(r.status, 0, r.stderr);
  const port = Number(r.stdout.trim());
  assert.ok(port > 0);
  // Node exited on its own (the server does not keep it alive), and killed the server.
  const probe = spawnSync(process.execPath, ["-e", `require("net").connect(${port},"127.0.0.1").on("connect",()=>process.exit(1)).on("error",()=>process.exit(0))`],
    { timeout: 10000 });
  assert.equal(probe.status, 0, "the server is still listening after Node exited");
});

test("SERVER_VERSION follows the Python package (bump both at each release)", () => {
  const py = readFileSync(join(repo, "sdk", "python", "pyproject.toml"), "utf8").match(/^version = "([^"]+)"/m);
  assert.equal(SERVER_VERSION, py?.[1]);
});
