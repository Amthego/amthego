// Parite avec le SDK Python (2026-12-21) : JWT OAuth (amthe_oauth.py), montant
// du grand livre (_fmt_amount), gardes d'outils (amthe_frameworks.py).
import { test } from "node:test";
import assert from "node:assert/strict";
import { generateKeyPairSync, sign, createHash, type KeyObject } from "node:crypto";
import {
  verifyJwt, verifyJwtWithJwks, JwksCache, serverJwk, verifyAmtheAccessToken, OAuthError, ledgerAmount, resultSha256, canonicalArgs,
  guardLangchainTool, guardOpenAITool, guardAiSdkTool, guardAiSdkTools, refusalText, ActionDenied, type Jwk, type ToolChecker,
} from "../src/index.js";

const b64 = (v: unknown) => Buffer.from(typeof v === "string" ? v : JSON.stringify(v)).toString("base64url");

function jwt(header: Record<string, unknown>, claims: Record<string, unknown>, key: KeyObject | null, alg: string): string {
  const data = `${b64(header)}.${b64(claims)}`;
  let sig = Buffer.alloc(0);
  if (key && alg === "RS256") sig = sign("sha256", Buffer.from(data), key);
  if (key && alg === "ES256") sig = sign("sha256", Buffer.from(data), { key, dsaEncoding: "ieee-p1363" });
  if (key && alg === "EdDSA") sig = sign(null, Buffer.from(data), key);
  return `${data}.${sig.toString("base64url")}`;
}

const NOW = 1_800_000_000;
const base = { iss: "https://as.example", aud: "amthe", exp: NOW + 300, scope: "amthe read" };

test("JWT : RS256, ES256, EdDSA acceptes ; tout le reste refuse avec sa raison", () => {
  const pairs = {
    RS256: generateKeyPairSync("rsa", { modulusLength: 2048 }),
    ES256: generateKeyPairSync("ec", { namedCurve: "P-256" }),
    EdDSA: generateKeyPairSync("ed25519"),
  };
  const keys: Jwk[] = Object.entries(pairs).map(([alg, p]) => ({ ...(p.publicKey.export({ format: "jwk" }) as Jwk), kid: alg }));
  const opts = { issuer: base.iss, audience: "amthe", now: NOW };
  for (const [alg, p] of Object.entries(pairs)) {
    const claims = verifyJwt(jwt({ alg, kid: alg }, base, p.privateKey, alg), keys, { ...opts, requiredScopes: ["amthe"] });
    assert.equal(claims.iss, base.iss);
  }
  const ed = pairs.EdDSA.privateKey;
  const refused = (token: string, why: string, o: Partial<typeof opts> & { requiredScopes?: string[]; algs?: ("RS256" | "ES256" | "EdDSA")[] } = {}) =>
    assert.throws(() => verifyJwt(token, keys, { ...opts, ...o }), (e: OAuthError) => e.reason === why, why);
  refused(jwt({ alg: "none", kid: "EdDSA" }, base, null, "none"), "alg_not_allowed");
  refused(jwt({ alg: "HS256", kid: "EdDSA" }, base, null, "HS256"), "alg_not_allowed");
  refused(jwt({ alg: "EdDSA", kid: "nope" }, base, ed, "EdDSA"), "unknown_kid");
  refused(jwt({ alg: "RS256", kid: "EdDSA" }, base, ed, "EdDSA"), "alg_key_mismatch");
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, base, pairs.ES256.privateKey, "ES256"), "bad_signature");
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, { ...base, iss: "x" }, ed, "EdDSA"), "wrong_issuer");
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, { ...base, aud: ["other"] }, ed, "EdDSA"), "wrong_audience");
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, { ...base, exp: NOW - 61 }, ed, "EdDSA"), "expired");
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, { ...base, exp: undefined }, ed, "EdDSA"), "expired");
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, { ...base, nbf: NOW + 120 }, ed, "EdDSA"), "not_yet_valid");
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, base, ed, "EdDSA"), "insufficient_scope", { requiredScopes: ["admin"] });
  refused(jwt({ alg: "EdDSA", kid: "EdDSA" }, base, ed, "EdDSA"), "alg_not_allowed", { algs: ["RS256"] });
  refused("a.b", "malformed");
  refused("a.b.c", "malformed");
  // Une valeur dans la tolerance passe ; audience en liste.
  verifyJwt(jwt({ alg: "EdDSA", kid: "EdDSA" }, { ...base, exp: NOW - 30, aud: ["x", "amthe"] }, ed, "EdDSA"), keys, opts);
});

test("JWKS : relue au plus toutes les ttl secondes, une fois par minute pour un kid inconnu ; HTTPS exige", async () => {
  assert.throws(() => new JwksCache("http://as.example/jwks"), (e: OAuthError) => e.reason === "jwks_url_must_be_https");
  const p = generateKeyPairSync("ed25519");
  const jwk = { ...(p.publicKey.export({ format: "jwk" }) as Jwk), kid: "k1" };
  let calls = 0;
  const cache = new JwksCache("https://as.example/jwks", 300, 1000, async () => { calls++; return { keys: [jwk, "pas une cle"] }; });
  const token = jwt({ alg: "EdDSA", kid: "k1" }, { ...base, exp: Date.now() / 1000 + 60 }, p.privateKey, "EdDSA");
  await verifyJwtWithJwks(token, cache, { issuer: base.iss, audience: "amthe" });
  await verifyJwtWithJwks(token, cache, { issuer: base.iss, audience: "amthe" });
  assert.equal(calls, 1);
  await assert.rejects(verifyJwtWithJwks(jwt({ alg: "EdDSA", kid: "k2" }, base, p.privateKey, "EdDSA"), cache, { issuer: base.iss, audience: "amthe" }),
    (e: OAuthError) => e.reason === "unknown_kid");
  assert.equal(calls, 2);
  const down = new JwksCache("http://127.0.0.1:1/jwks", 300, 1000, async () => { throw new Error("down"); });
  await assert.rejects(down.get("k1"), (e: OAuthError) => e.reason === "jwks_unavailable");
});

test("JWK du serveur et JWT d'acces AMTHE : meme kid que Python (RFC 7638)", () => {
  const hex = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a";
  assert.deepEqual(serverJwk(hex), {
    kty: "OKP", crv: "Ed25519", x: "11qYAYKxCrfVS_7TyWQHOg7hcvPapiMlrwIaaPcHURo", kid: "kPrK_qmxVWaYVA9wwBF6Iuo3vVzz7TxHCTwXBygrS4k", alg: "EdDSA", use: "sig",
  });
  const p = generateKeyPairSync("ed25519");
  const pub = Buffer.from((p.publicKey.export({ format: "jwk" }) as Jwk).x!, "base64url").toString("hex");
  const claims = { iss: "amthe", aud: "https://api.example", exp: NOW + 60, authorization_details: [{ type: "amthe_action", actions: ["pay"], amount: "100.50" }] };
  const token = jwt({ alg: "EdDSA", kid: serverJwk(pub).kid }, claims, p.privateKey, "EdDSA");
  verifyAmtheAccessToken(token, pub, { audience: "https://api.example", now: NOW, action: "pay", amount: 100.5 });
  verifyAmtheAccessToken(token, pub, { audience: "https://api.example", now: NOW, amount: "100.500" });
  assert.throws(() => verifyAmtheAccessToken(token, pub, { audience: "https://api.example", now: NOW, amount: 100.51 }), (e: OAuthError) => e.reason === "wrong_amount");
  assert.throws(() => verifyAmtheAccessToken(token, pub, { audience: "https://api.example", now: NOW + 70 }), (e: OAuthError) => e.reason === "expired");
});

test("montant du grand livre : le meme texte que Python, sans arrondi", () => {
  const py: [string | number, string][] = [["100", "100"], ["100.0000000001", "100.0000000001"], ["1e3", "1000"], ["-0.0", "0"], ["0.50", "0.5"],
    ["1E-7", "0.0000001"], ["-12.300", "-12.3"], [" 42 ", "42"], ["007", "7"], [".5", "0.5"], ["5.", "5"], [1e21, "1000000000000000000000"],
    [0.1, "0.1"], ["123456789012345678901234567890", "123456789012345678901234567890"]];
  for (const [v, want] of py) assert.equal(ledgerAmount(v), want, String(v));
  for (const bad of ["abc", "", "1e", "--1", "nan", "inf", Infinity, NaN, "1e99999"]) assert.throws(() => ledgerAmount(bad as string), String(bad));
  assert.equal(resultSha256("ok"), createHash("sha256").update("ok").digest("hex"));
  assert.equal(resultSha256({ b: 1, a: [true] }), createHash("sha256").update(canonicalArgs({ a: [true], b: 1 })).digest("hex"));
  assert.equal(resultSha256(Buffer.from([1, 2])), createHash("sha256").update(Buffer.from([1, 2])).digest("hex"));
});

/** Une porte factice : refuse au-dela de 100, ou tout si `down`. */
function fakeGate(down = false): ToolChecker & { seen: unknown[] } {
  const seen: unknown[] = [];
  return {
    seen,
    async check(action, args, amountArg) {
      seen.push([action, args, amountArg]);
      if (down) throw new Error("ECONNREFUSED");
      const a = args as Record<string, unknown>;
      if (amountArg && Number(a[amountArg]) > 100) throw new ActionDenied(action, "conditions_not_met", "MAY", `MAY ${action} <=100`);
      return JSON.parse(JSON.stringify(args));
    },
  };
}

test("gardes d'outils : LangChain, OpenAI Agents, SDK AI ; refus rendu au modele ou leve", async () => {
  const gate = fakeGate();
  // LangChain.js : `invoke` valide puis appelle `this._call`.
  class Tool {
    name = "refund_order";
    metadata = { team: "billing" };
    calls: unknown[] = [];
    async _call(arg: unknown) { this.calls.push(arg); return `refunded ${(arg as { amount: number }).amount}`; }
    async invoke(input: unknown) { return this._call(input); }
  }
  const lc = new Tool();
  const glc = guardLangchainTool(lc, gate, { amountArg: "amount" });
  assert.equal(glc.name, "refund_order");
  assert.deepEqual((glc as unknown as { metadata: unknown }).metadata, { team: "billing", amthe_action: "refund_order" });
  assert.equal(await glc.invoke({ amount: 80 }), "refunded 80");
  const msg = await glc.invoke({ amount: 500 });
  assert.equal(msg, 'Refused by Amthego: action "refund_order", reason conditions_not_met, rule "MAY refund_order <=100". The tool was not run.');
  assert.deepEqual(lc.calls, [{ amount: 80 }]);
  await assert.rejects(guardLangchainTool(lc, gate, { amountArg: "amount", onDeny: "raise" }).invoke({ amount: 500 }), ActionDenied);

  // OpenAI Agents : `invoke(ctx, input JSON)`.
  const oa = { type: "function", name: "pay_invoice", invoke: async (_c: unknown, input: string) => `paid ${JSON.parse(input).amount}` };
  const goa = guardOpenAITool(oa, gate, { amountArg: "amount", action: "pay" });
  assert.equal(goa.type, "function");
  assert.equal(await goa.invoke({}, '{"amount": 10}'), "paid 10");
  assert.match(String(await goa.invoke({}, '{"amount": 101}')), /^Refused by Amthego: action "pay"/);
  assert.match(String(await goa.invoke({}, "[1]")), /arguments_illisibles/);

  // SDK AI : `execute(input, options)` ; l'action est la cle.
  const ai = { description: "send", execute: async (input: { to: string }) => `sent to ${input.to}` };
  assert.equal(await guardAiSdkTool(ai, gate, { action: "send_mail" }).execute!({ to: "a" }), "sent to a");
  const tools = guardAiSdkTools({ send_mail: ai, client_side: { description: "no execute" } }, gate);
  assert.equal(await tools.send_mail.execute!({ to: "b" }), "sent to b");
  assert.equal((tools.client_side as { execute?: unknown }).execute, undefined);
  assert.throws(() => guardAiSdkTool({ description: "x" }, gate, { action: "x" }), /no execute/);
  assert.deepEqual(gate.seen.at(-1), ["send_mail", { to: "b" }, undefined]);

  // Ferme par defaut : porte injoignable -> l'outil ne tourne pas.
  const down = guardOpenAITool(oa, fakeGate(true), {});
  assert.match(String(await down.invoke({}, "{}")), /reason amthe_indisponible:Error/);
  assert.equal(refusalText(new ActionDenied("a", "forbidden")), 'Refused by Amthego: action "a", reason forbidden. The tool was not run.');
  assert.throws(() => guardOpenAITool(oa, {} as ToolChecker), TypeError);
});
