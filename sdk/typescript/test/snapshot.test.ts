// Objet reference fige (2026-12-13) : le jeton lie l'empreinte de ce que
// designe un argument (une facture), et la garde la verifie avant d'executer.
import { test } from "node:test";
import assert from "node:assert/strict";
import { sign } from "node:crypto";
import { generatePrivateKey, publicHex } from "../src/signing.js";
import {
  AmtheGuard, Unauthorized, tokenMessage, argsSha256, encodeToken, callBody, TOKEN_HEADER,
  snapshotSha256, withSnapshots, verifySnapshots, type AuthorizationToken,
} from "../src/index.js";

// Memes empreintes que amthe_guard.snapshot_sha256 en Python.
test("empreintes identiques a Python, le type en fait partie", () => {
  const vectors: [unknown, string][] = [
    [Buffer.from("80"), "b5bc8073cf42f4531a71955788e874610c3e12774834632a3ad5f2efd8e25190"],
    ["80", "5f16cd599f06818242aa20be46f94fb2d0b91f4cdbb6653016f936a15af57c51"],
    [80, "b5f4d70ab9bb5d5ad13a770e3cf8b24ac5307e0d5a84001cf4cff253897036f7"],
    [{ total: 80, iban: "FR76" }, "fd705cd3d3f3299c4de613bec057d16c5af6de9f8caafd2195f2e8116f528811"],
    [[1, "é", null, true, 1.5], "77d8dd49bd56c0edea380794c770ca545d06db23abf49f52737198597d004a1f"],
  ];
  for (const [v, h] of vectors) assert.equal(snapshotSha256(v), h, JSON.stringify(v));
});

const book: Record<string, unknown> = { "F-12": { total: 80, iban: "FR76" } };
const load = (id: unknown) => { const x = book[id as string]; if (x === undefined) throw new Error("absent"); return x; };
const reason = async (p: Promise<unknown>) => { try { await p; return "ok"; } catch (e) { return (e as Unauthorized).reason; } };

test("withSnapshots / verifySnapshots : chaque ecart est refuse", async () => {
  const args = await withSnapshots({ invoice_id: "F-12" }, { invoice_id: load });
  assert.deepEqual(await verifySnapshots(args, { invoice_id: load }), { invoice_id: "F-12" });
  const cases: [(a: Record<string, any>) => void, string][] = [
    [(a) => { delete a.$resolved; }, "snapshot_missing:invoice_id"],
    [(a) => { a.$resolved = {}; }, "snapshot_missing:invoice_id"],
    [(a) => { a.$resolved = { ...a.$resolved, other: "x" }; }, "snapshot_unexpected:other"],
    [(a) => { a.$resolved = ["x"]; }, "snapshot_malformed"],
    [(a) => { a.$resolved = { invoice_id: "0".repeat(64) }; }, "snapshot_changed:invoice_id"],
    [(a) => { a.invoice_id = "F-99"; }, "snapshot_unavailable:invoice_id"],
    [(a) => { delete a.invoice_id; }, "snapshot_arg_missing:invoice_id"],
  ];
  for (const [mutate, why] of cases) {
    const a = structuredClone(args);
    mutate(a);
    assert.equal(await reason(verifySnapshots(a, { invoice_id: load })), why);
  }
  await assert.rejects(withSnapshots({ invoice_id: "F-12", $resolved: {} }, { invoice_id: load }));
  await assert.rejects(withSnapshots({ invoice_id: "F-12" }, {}));
});

const server = generatePrivateKey();
function token(action: string, args: unknown, id: string): AuthorizationToken {
  const t: AuthorizationToken = { agent: "bot", action, request_id: id, issued_at: 1000, expires_at: 1060,
    audit_hash: "sha256:" + "0".repeat(64), signature: "", amount: null, agent_key: null, args_sha256: argsSha256(args) };
  return { ...t, signature: sign(null, tokenMessage(t), server).toString("hex") };
}

test("execute : facture modifiee apres l'autorisation, jeton brule, rien n'est paye", async () => {
  const g = new AmtheGuard(publicHex(server), { clock: () => 1010, requireProof: false, requireArgs: true });
  const paid: unknown[] = [];
  const pay = (a: Record<string, unknown>) => { paid.push(a); return "paye"; };
  const call = async (args: Record<string, unknown>, id: string, resolvers?: Record<string, typeof load>) =>
    reason(g.execute({ [TOKEN_HEADER]: encodeToken(token("pay_invoice", args, id)) }, callBody(args), "pay_invoice", pay,
                     resolvers ? { resolvers } : {}));

  const args = await withSnapshots({ invoice_id: "F-12" }, { invoice_id: load });
  assert.equal(await call(args, "r1", { invoice_id: load }), "ok");
  assert.deepEqual(paid, [{ invoice_id: "F-12" }], "la fonction recoit les arguments sans $resolved");

  const later = await withSnapshots({ invoice_id: "F-12" }, { invoice_id: load });
  book["F-12"] = { total: 80, iban: "GB33" };   // l'IBAN change entre l'accord et le paiement
  assert.equal(await call(later, "r2", { invoice_id: load }), "snapshot_changed:invoice_id");
  assert.equal(paid.length, 1);
  // Le jeton est consomme : le rejouer ne sert a rien.
  assert.equal(await reason(g.execute({ [TOKEN_HEADER]: encodeToken(token("pay_invoice", later, "r2")) }, callBody(later),
    "pay_invoice", pay, { resolvers: { invoice_id: load } })), "already_used");

  // Une empreinte que la garde ne verifie pas : refusee, pas de fausse assurance.
  const fresh = await withSnapshots({ invoice_id: "F-12" }, { invoice_id: load });
  assert.equal(await call(fresh, "r3"), "snapshot_not_checked");
  // La garde attend une empreinte que l'appel n'a pas : refuse.
  assert.equal(await call({ invoice_id: "F-12" }, "r4", { invoice_id: load }), "snapshot_missing:invoice_id");
  assert.equal(paid.length, 1);
});
