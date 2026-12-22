// Le SDK TypeScript donne exactement conformance/vectors.json (comme Python et Rust).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join, dirname } from "node:path";
import { signingBytes, signMessage, privateKeyFromRaw, publicHex, AmtheGuard, Unauthorized, tokenMessage,
         render, parse, first, WireError, type AuthorizationToken } from "../src/index.js";

const repo = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..", "..");
const V = JSON.parse(readFileSync(join(repo, "conformance", "vectors.json"), "utf8"));

test("octets canoniques et signatures = vecteurs", () => {
  const key = privateKeyFromRaw(Buffer.from(V.agent_private_key, "hex"));
  assert.equal(publicHex(key), V.agent_public_key);
  for (const c of V.signing) {
    assert.equal(signingBytes(c.message).toString("utf8"), c.canonical, c.name);
    assert.equal(signMessage(c.message, key), c.message.intent.signature, c.name);
  }
});

test("message et verdicts des jetons = vecteurs", async () => {
  const t = V.token;
  const base: AuthorizationToken = { ...t.fields, signature: t.signature };
  assert.equal(tokenMessage(base).toString("utf8"), t.message);
  for (const c of t.verdicts) {
    const guard = new AmtheGuard(t.server_public_key, { skew: t.skew, clock: () => c.now, requireProof: false, requireArgs: false });
    let got = "ok";
    try {
      guard.check({ ...base, ...(c.token ?? {}) }, c.action, c.agent, c.amount);
    } catch (e) {
      got = (e as Unauthorized).reason;
    }
    assert.equal(got, c.expect, c.case);
  }
});

test("maxAge refuse un jeton trop vieux avant son expiration", () => {
  const t = V.token;
  const tok: AuthorizationToken = { ...t.fields, signature: t.signature }; // issued_at 1000, expires_at 1060
  const verdict = (now: number, maxAge?: number) => {
    const g = new AmtheGuard(t.server_public_key, { skew: 0, clock: () => now, requireProof: false, requireArgs: false, maxAge });
    try {
      g.check(tok, "refund_order", "bot", "80");
      return "ok";
    } catch (e) {
      return (e as Unauthorized).reason;
    }
  };
  assert.equal(verdict(1010), "ok");
  assert.equal(verdict(1004, 5), "ok");
  assert.equal(verdict(1010, 5), "expired");
  assert.equal(verdict(1010, 0), "ok");
  assert.throws(() => new AmtheGuard(t.server_public_key, { maxAge: -1 }));
});

test("format texte : valeurs interdites refusees, guillemets si besoin, relecture", () => {
  const text = render({ version: "v5.0.0", mode: "A", meta: { encoder: "a" , produced_by: "a"},
                        intent: { purpose: "inform", sender: "a", receiver: "server", reason: "prod, jamais [x]" } });
  assert.match(text, /reason="prod, jamais \[x\]"/);
  assert.equal(first(parse(text), "INTENT_PAYLOAD").reason, "prod, jamais [x]");
  for (const bad of ['a"b', "a\nb", " a", "x---END---"]) {
    assert.throws(() => render({ version: "v5.0.0", mode: "A", meta: { encoder: "a", produced_by: "a" },
                                 intent: { purpose: "p", sender: "a", receiver: "s", note: bad } }), WireError);
  }
});

// -- Liaison, corps d'arguments et montants (2026-12-22, red team) ------------
import { argsSha256, strictJsonCheck, decimal, proofMessage } from "../src/index.js";

const strictArgs = (text: string): unknown => {
  const v = JSON.parse(text);
  strictJsonCheck(text);
  return v;
};

test("liaison a la cle et aux arguments = vecteurs", () => {
  const b = V.binding;
  const bound: AuthorizationToken = { ...b.bound.fields, signature: b.bound.signature };
  assert.equal(proofMessage(bound, Buffer.from('{"amount":80,"order_id":42}')).toString("utf8"), b.proof_message);
  for (const c of b.cases) {
    const t = b[c.token];
    const tok: AuthorizationToken = { agent_key: null, ...t.fields, signature: t.signature };
    assert.equal(tokenMessage(tok).toString("utf8"), t.message);
    const g = new AmtheGuard(V.token.server_public_key, { skew: 0, clock: () => 1010, requireProof: c.require_proof, requireArgs: c.require_args });
    let got = "ok";
    try {
      g.check(tok, "refund_order", "bot", "80", c.proof ?? undefined, c.body, c.args === null ? undefined : strictArgs(c.args));
    } catch (e) {
      got = (e as Unauthorized).reason;
    }
    assert.equal(got, c.expect, c.case);
  }
});

test("plusieurs cles du serveur = vecteurs", () => {
  const b = V.binding;
  for (const k of V.server_keys.cases) {
    if (k.expect === "bad_key") {
      assert.throws(() => new AmtheGuard(k.keys), Error, k.case);
      continue;
    }
    for (const c of b.cases) {
      const t = b[c.token];
      const tok: AuthorizationToken = { agent_key: null, ...t.fields, signature: t.signature };
      const g = new AmtheGuard(k.keys, { skew: 0, clock: () => 1010, requireProof: c.require_proof, requireArgs: c.require_args });
      let got = "ok";
      try {
        g.check(tok, "refund_order", "bot", "80", c.proof ?? undefined, c.body, c.args === null ? undefined : strictArgs(c.args));
      } catch (e) {
        got = (e as Unauthorized).reason;
      }
      assert.equal(got, k.expect === "same" ? c.expect : "bad_signature", `${k.case} / ${c.case}`);
    }
  }
});

test("corps d'arguments : empreinte ou refus = vecteurs", () => {
  for (const v of V.args) {
    let got: string | null;
    try { got = argsSha256(strictArgs(v.body)); } catch { got = null; }
    assert.equal(got, v.sha256, v.body.slice(0, 80));
  }
});

test("montants : meme lecture = vecteurs", () => {
  for (const v of V.amounts) {
    const x = decimal(v.a), y = decimal(v.b);
    assert.equal(x !== null && y !== null && x === y, v.equal, JSON.stringify(v));
  }
});
