// Recus d'execution, grand livre, preuves exigees, JWT d'acces OAuth et rejeu
// en lot, contre le VRAI serveur (target/debug/amthe_parser). Saute s'il n'est
// pas compile. Meme comportement que le SDK Python (test_ledger_live.py,
// test_evidence_live.py, test_oauth_live.py).
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { connect } from "node:net";
import {
  AmtheAgent, ActionDenied, ControlDenied, verifyLedgerEntry, verifyExecutionReceipt, verifyAmtheAccessToken, verifyJwt, serverJwk,
  OAuthError,
} from "../src/index.js";

const repo = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..", "..");
const binary = join(repo, "target", "debug", "amthe_parser");
const PORT = 6271;
const REST = 9301;
const skip = !existsSync(binary) && "cargo build --bin amthe_parser requis";
let proc: ChildProcess;
let work: string;
let key: string;

const open = () => new Promise<boolean>((res) => {
  const s = connect({ port: PORT, host: "127.0.0.1" }, () => { s.end(); res(true); });
  s.on("error", () => res(false));
});

before(async () => {
  if (skip) return;
  work = mkdtempSync(join(tmpdir(), "amthe_ts_rc_"));
  const env: NodeJS.ProcessEnv = {};
  for (const [k, v] of Object.entries(process.env)) if (!k.startsWith("AMTHE_")) env[k] = v;
  Object.assign(env, {
    AMTHE_PORT: String(PORT), AMTHE_REST_PORT: String(REST), AMTHE_KB_VERIFY: "off", AMTHE_POLICY_AUTHORS: "owner_*",
    AMTHE_ACTION_DEFAULT: "deny", AMTHE_SERVER_NAME: "acme", AMTHE_EXECUTORS: "gate_*", AMTHE_LEDGER_SOURCES: "ledger_*",
    AMTHE_LEDGER_ACTIONS: "ship_*", AMTHE_EVIDENCE_SOURCES: "invoice:reader_*",
    AMTHE_EVIDENCE_REQUIRED: "deliver_*:invoice(invoice_id;to_iban,amount)",
  });
  proc = spawn(binary, [], { cwd: work, env, stdio: "ignore" });
  for (let i = 0; i < 120 && !(await open()); i++) await new Promise((r) => setTimeout(r, 250));
  key = readFileSync(join(work, "amthe_adn.db.server_key.pub"), "utf8").trim();
});

after(() => { proc?.kill(); });

const uid = () => Math.random().toString(36).slice(2, 10);
const make = async (prefix: string) => {
  const a = new AmtheAgent(`${prefix}_${uid()}`, { port: PORT, keyFile: join(work, ".amthe", `agent_${prefix}_${uid()}.key`) });
  assert.ok(await a.register());
  return a;
};
const allow = (owner: AmtheAgent, bot: AmtheAgent, action: string, cond: Record<string, string> = {}) =>
  owner.sendRelations([{ type: "PERFORM", subject: bot.name, object: action, modality: "MAY", ...cond }]);
const ref = () => "pi_" + uid() + uid();

test("recu d'execution, statut signe et grand livre", { skip }, async () => {
  const owner = await make("owner"), bot = await make("bot"), gate = await make("gate"), bank = await make("ledger");
  await allow(owner, bot, "pay_invoice");
  const iban = "FR7630006000011234567890189";
  const tok = await bot.authorize("pay_invoice", 499, { args: { iban, currency: "EUR" } });
  assert.equal((await bot.executionStatus({ token: tok }, key)).status, "pending");
  // Seul un executant inscrit donne un recu, jamais l'agent lui-meme.
  await assert.rejects(bot.reportExecution(tok, "ok"), (e: ControlDenied) => e.reason.length > 0);
  const rc = await gate.reportExecution(tok, "ok", { result: { paid: true }, serverKey: key });
  assert.equal(rc.status, "ok");
  assert.match(rc.result_sha256 ?? "", /^[0-9a-f]{64}$/);
  assert.throws(() => verifyExecutionReceipt({ ...rc, status: "failed" }, key), (e: ControlDenied) => e.reason === "bad_receipt_hash");
  await assert.rejects(gate.reportExecution(tok, "ok"), ControlDenied);

  // Le grand livre ecrit l'IBAN autrement : meme valeur une fois normalisee.
  const out = await bank.reportLedger(ref(), "pay_invoice", "settled", {
    token: tok, amount: 499, currency: "eur", payeeArg: "iban", payee: "fr7630006000011234567890189", serverKey: key,
  });
  assert.equal(out.verdict, "verified");
  assert.equal(out.payee_checked, "true");
  assert.equal(out.agent, bot.name);
  assert.throws(() => verifyLedgerEntry({ ...out, verdict: "ghost" }, key), (e: ControlDenied) => e.reason === "bad_entry_hash");
  const st = await bot.executionStatus({ token: tok }, key);
  assert.equal(st.status, "ok");
  assert.equal(st.ledger, "verified");
  // L'agent ne confirme pas son propre paiement ; montant exact, sans arrondi.
  const t2 = await bot.authorize("pay_invoice", "100.0000000001");
  await assert.rejects(bot.reportLedger(ref(), "pay_invoice", "settled", { token: t2, amount: "100.0000000001" }), ControlDenied);
  // Plus que permis, d'un dix-milliardieme : pas verifie (comparaison exacte).
  const v2 = await bank.reportLedger(ref(), "pay_invoice", "settled", { token: t2, amount: "100.0000000002" });
  assert.equal(v2.verdict, "mismatch_amount");
  assert.equal((await bank.reportLedger(ref(), "pay_invoice", "settled", {})).verdict, "ghost");
});

test("preuve exigee : declaree par sa source, comparee aux arguments", { skip }, async () => {
  const owner = await make("owner"), bot = await make("bot"), reader = await make("reader");
  // Une action qui exige une preuve est un paiement protege : sa regle vient de
  // DEUX auteurs, publiee a l'identique.
  const co = await make("owner");
  const rule = [{ type: "PERFORM", subject: bot.name, object: "deliver_order", modality: "MAY", amount_at_most: "1000" }];
  await owner.publishPolicy(rule, key);
  await co.publishPolicy(rule, key);
  const inv = "F-" + uid();
  const args = { invoice_id: inv, to_iban: "FR7630006000011234567890189", amount: 500 };
  const refused = async (a: typeof args) => {
    try {
      await bot.authorize("deliver_order", a.amount, { args: a });
    } catch (e) {
      assert.ok(e instanceof ActionDenied);
      return [e.reason, e.rule];
    }
    return ["allowed"];
  };
  assert.equal((await refused(args))[0], "evidence_missing");
  await assert.rejects(bot.submitEvidence("invoice", inv, { to_iban: args.to_iban, amount: 500 }), (e: ControlDenied) => e.reason === "not_authorized");
  await reader.submitEvidence("invoice", inv, { to_iban: args.to_iban, amount: 500 });
  assert.deepEqual(await refused({ ...args, amount: 900 }), ["evidence_mismatch", "evidence:invoice.amount"]);
  assert.deepEqual(await refused(args), ["allowed"]);
  await reader.voidEvidence("invoice", inv, "facture annulee");
  assert.notEqual((await refused(args))[0], "allowed");
});

test("jeton AMTHE en JWT d'acces OAuth, verifie avec la JWKS du serveur", { skip }, async () => {
  const owner = await make("owner"), bot = await make("bot");
  await allow(owner, bot, "refund_order");
  const aud = "https://billing.example/api";
  const { token, accessToken } = await bot.authorizeOauth("refund_order", aud, 80, { bindKey: true, args: { order_id: 42 }, resource: "order:17" });
  await assert.rejects(bot.authorizeOauth("wipe_db", aud), ActionDenied);
  const jwks = (await (await fetch(`http://127.0.0.1:${REST}/.well-known/jwks.json`)).json()) as { keys: unknown[] };
  assert.deepEqual(jwks.keys, [serverJwk(key)]);
  const claims = verifyJwt(accessToken, [serverJwk(key)], { issuer: "acme", audience: aud, algs: ["EdDSA"] });
  assert.equal(claims.sub, bot.name);
  assert.equal(claims.jti, token.audit_hash);
  const d = (claims.authorization_details as Record<string, unknown>[])[0];
  assert.deepEqual([d.type, d.actions, d.amount, d.args_sha256, d.resource], ["amthe_action", ["refund_order"], "80", token.args_sha256, "order:17"]);
  verifyAmtheAccessToken(accessToken, key, { audience: aud, issuer: "acme", action: "refund_order", amount: "80.0" });
  for (const [o, why] of [[{ action: "wipe_db" }, "wrong_action"], [{ amount: 81 }, "wrong_amount"], [{ audience: "https://other.example" }, "wrong_audience"],
    [{ issuer: "other" }, "wrong_issuer"]] as const) {
    assert.throws(() => verifyAmtheAccessToken(accessToken, key, { audience: aud, issuer: "acme", ...o }), (e: OAuthError) => e.reason === why);
  }
  const [h, c, s] = accessToken.split(".");
  const forged = Buffer.from(JSON.stringify({ ...claims, sub: "mallory" })).toString("base64url");
  assert.throws(() => verifyAmtheAccessToken(`${h}.${forged}.${s}`, key, { audience: aud, issuer: "acme" }), (e: OAuthError) => e.reason === "bad_signature");
  void c;
});

test("rejeu en lot : tout, puis ce qu'un changement de politique a touche", { skip }, async () => {
  const owner = await make("owner"), bot = await make("bot"), other = await make("bot");
  await allow(owner, bot, "close_ticket");
  const seqOf = async (action: string) => {
    const { response } = await bot.requestAction(action);
    return Number(response.audit.seq);
  };
  const first = await seqOf("close_ticket");
  await seqOf("reopen_all");
  await seqOf("close_ticket");
  let page = await owner.replayDecisions({ fromSeq: first, agent: bot.name });
  assert.deepEqual([page.scanned, page.shown, page.nextSeq], [3, 3, null]);
  assert.deepEqual(page.decisions.map((d) => d.verdict), ["consistent", "ambiguous", "consistent"]);
  assert.equal(page.decisions[0].seq, String(first));
  await owner.sendRelations([{ type: "PERFORM", subject: bot.name, object: "close_ticket", modality: "MUST_NOT", priority: "5" }]);
  page = await owner.replayDecisions({ fromSeq: first, agent: bot.name, verdict: "policy_changed" });
  assert.deepEqual([page.scanned, page.shown], [3, 2]);
  assert.ok(page.decisions.every((d) => d.changed === "rules" && d.then === "allowed" && d.today === "denied" && d.todayReason === "forbidden"));
  page = await owner.replayDecisions({ fromSeq: first, agent: bot.name, limit: 2 });
  assert.equal(page.scanned, 2);
  assert.ok(page.nextSeq !== null);
  assert.equal((await owner.replayDecisions({ fromSeq: page.nextSeq!, agent: bot.name })).scanned, 1);
  // Un agent ne voit que les siennes.
  assert.equal((await other.replayDecisions({ fromSeq: first, agent: bot.name })).scanned, 0);
  const one = await owner.replayDecision({ seq: first });
  assert.deepEqual([one.verdict, one.changed, one.settingsRecorded], ["policy_changed", "rules", "true"]);
});
