// JWT d'acces OAuth, dans les deux sens (spec 7.12) : portage de
// sdk/python/amthe_oauth.py.
//
// 1. AMTHE -> une API OAuth. `agent.authorizeOauth(action, audience)` rend le
//    jeton AMTHE ET un JWT d'acces (at+jwt, EdDSA, RFC 9068) signe par la cle du
//    serveur, avec `authorization_details` (RFC 9396). L'API le verifie avec
//    `verifyAmtheAccessToken` (ou la JWKS du serveur, GET /.well-known/jwks.json).
// 2. Un serveur d'autorisation -> AMTHE. `verifyJwt` et `JwksCache` verifient
//    les JWT d'acces d'un serveur OAuth 2.1 (RS256, ES256, EdDSA).
//
// Ferme par defaut : alg=none, HS*, un kid inconnu, une signature fausse, un
// autre emetteur, une autre audience, un jeton expire ou pas encore valide sont
// refuses (OAuthError, avec la raison).
import { createHash, createPublicKey, verify, type KeyObject, type webcrypto } from "node:crypto";

type JsonWebKey = webcrypto.JsonWebKey;
import { ledgerAmount } from "./agent.js";

export const ALGS = ["RS256", "ES256", "EdDSA"] as const;
export type Alg = (typeof ALGS)[number];
export type Jwk = JsonWebKey & { kid?: string; alg?: string; use?: string };
export type Claims = Record<string, unknown>;

export class OAuthError extends Error {
  constructor(public readonly reason: string) {
    super(reason);
  }
}

const b64d = (s: string): Buffer => {
  if (!/^[A-Za-z0-9_-]*$/.test(s)) throw new OAuthError("malformed");
  return Buffer.from(s, "base64url");
};
const b64e = (b: Buffer): string => b.toString("base64url");

/** Cle publique d'une JWK (RSA, EC P-256, OKP Ed25519). */
export function publicKey(jwk: Jwk): KeyObject {
  const ok = jwk.kty === "RSA" || (jwk.kty === "EC" && jwk.crv === "P-256") || (jwk.kty === "OKP" && jwk.crv === "Ed25519");
  if (!ok) throw new OAuthError("unsupported_key");
  try {
    return createPublicKey({ key: jwk as JsonWebKey, format: "jwk" });
  } catch {
    throw new OAuthError("unsupported_key");
  }
}

function verifySig(alg: Alg, key: KeyObject, data: Buffer, sig: Buffer): void {
  const t = key.asymmetricKeyType;
  let ok: boolean;
  if (alg === "RS256" && t === "rsa") ok = verify("sha256", data, key, sig);
  else if (alg === "ES256" && t === "ec") {
    if (sig.length !== 64) throw new OAuthError("bad_signature");
    ok = verify("sha256", data, { key, dsaEncoding: "ieee-p1363" }, sig);
  } else if (alg === "EdDSA" && t === "ed25519") ok = verify(null, data, key, sig);
  else throw new OAuthError("alg_key_mismatch");
  if (!ok) throw new OAuthError("bad_signature");
}

export interface VerifyOptions {
  issuer: string;
  audience: string;
  /** Secondes unix (par defaut maintenant). */
  now?: number;
  /** Tolerance d'horloge, en secondes (60 par defaut). */
  leeway?: number;
  algs?: readonly Alg[];
  requiredScopes?: readonly string[];
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

function parse(token: string): { h64: string; c64: string; header: Record<string, unknown>; claims: Claims; sig: Buffer } {
  if (typeof token !== "string" || token.split(".").length !== 3 || token.length > 16384) throw new OAuthError("malformed");
  const [h64, c64, s64] = token.split(".");
  let header: unknown, claims: unknown, sig: Buffer;
  try {
    header = JSON.parse(b64d(h64).toString("utf8"));
    claims = JSON.parse(b64d(c64).toString("utf8"));
    sig = b64d(s64);
  } catch {
    throw new OAuthError("malformed");
  }
  if (!isObj(header) || !isObj(claims)) throw new OAuthError("malformed");
  return { h64, c64, header, claims, sig };
}

function check(token: string, pick: (kid: string | undefined) => Jwk | null, o: VerifyOptions): Claims {
  const { h64, c64, header, claims, sig } = parse(token);
  const alg = header.alg;
  if (typeof alg !== "string" || !(o.algs ?? ALGS).includes(alg as Alg)) throw new OAuthError("alg_not_allowed");
  const kid = typeof header.kid === "string" ? header.kid : undefined;
  if (header.kid !== undefined && kid === undefined) throw new OAuthError("unknown_kid");
  const jwk = pick(kid);
  if (!jwk) throw new OAuthError("unknown_kid");
  verifySig(alg as Alg, publicKey(jwk), Buffer.from(`${h64}.${c64}`), sig);
  const now = o.now ?? Date.now() / 1000;
  const leeway = o.leeway ?? 60;
  if (claims.iss !== o.issuer) throw new OAuthError("wrong_issuer");
  const aud = claims.aud;
  if (!(aud === o.audience || (Array.isArray(aud) && aud.includes(o.audience)))) throw new OAuthError("wrong_audience");
  if (!isNum(claims.exp) || now > claims.exp + leeway) throw new OAuthError("expired");
  if (isNum(claims.nbf) && now + leeway < claims.nbf) throw new OAuthError("not_yet_valid");
  if (o.requiredScopes?.length) {
    const have = new Set([...String(claims.scope ?? "").split(/\s+/).filter((x) => x), ...(Array.isArray(claims.scp) ? claims.scp.map(String) : [])]);
    if (!o.requiredScopes.every((s) => have.has(s))) throw new OAuthError("insufficient_scope");
  }
  return claims;
}

function fromList(keys: readonly Jwk[]): (kid: string | undefined) => Jwk | null {
  return (kid) => {
    const found = keys.filter((k) => kid === undefined || k.kid === kid);
    return found.length === 1 || (found.length && kid !== undefined) ? found[0] : null;
  };
}

/** Verifie un JWT avec une liste de JWK et rend ses claims. Leve OAuthError sinon. */
export function verifyJwt(token: string, keys: readonly Jwk[], opts: VerifyOptions): Claims {
  return check(token, fromList(keys), opts);
}

/** Verifie un JWT avec la JWKS d'un serveur d'autorisation (JwksCache). */
export async function verifyJwtWithJwks(token: string, jwks: JwksCache, opts: VerifyOptions): Promise<Claims> {
  const { header } = parse(token);
  const kid = typeof header.kid === "string" ? header.kid : undefined;
  const jwk = await jwks.get(kid);
  return check(token, () => jwk, opts);
}

/**
 * JWKS d'un serveur d'autorisation, relue au plus toutes les `ttl` secondes, et
 * au plus une fois par minute pour un kid inconnu (rotation). HTTPS exige, sauf
 * en local.
 */
export class JwksCache {
  private keys: Jwk[] = [];
  private at = 0;
  private missAt = 0;
  private readonly fetchDoc: () => Promise<unknown>;

  constructor(public readonly url: string, private readonly ttl = 300, timeoutMs = 5000, fetchDoc?: () => Promise<unknown>) {
    const local = /^http:\/\/(127\.0\.0\.1|localhost|\[::1\])([:/]|$)/.test(url);
    if (!(url.startsWith("https://") || local)) throw new OAuthError("jwks_url_must_be_https");
    this.fetchDoc = fetchDoc ?? (async () => {
      const r = await fetch(url, { signal: AbortSignal.timeout(timeoutMs), redirect: "error" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const text = await r.text();
      if (text.length > 1 << 20) throw new Error("JWKS trop grande");
      return JSON.parse(text);
    });
  }

  private async refresh(): Promise<void> {
    const doc = await this.fetchDoc();
    const keys = isObj(doc) && Array.isArray(doc.keys) ? doc.keys : [];
    this.keys = keys.filter(isObj) as Jwk[];
    this.at = Date.now() / 1000;
  }

  private find(kid: string | undefined): Jwk | null {
    if (kid === undefined) return this.keys.length === 1 ? this.keys[0] : null;
    return this.keys.find((k) => k.kid === kid) ?? null;
  }

  async get(kid: string | undefined): Promise<Jwk | null> {
    if (Date.now() / 1000 - this.at > this.ttl) {
      try {
        await this.refresh();
      } catch {
        if (!this.keys.length) throw new OAuthError("jwks_unavailable");
      }
    }
    let k = this.find(kid);
    if (k === null && Date.now() / 1000 - this.missAt > 60) {
      this.missAt = Date.now() / 1000;
      try {
        await this.refresh();
      } catch {
        // garder les cles connues
      }
      k = this.find(kid);
    }
    return k;
  }
}

/** JWK de la cle publique d'un serveur AMTHE, avec son kid (RFC 7638), comme /.well-known/jwks.json. */
export function serverJwk(serverPublicHex: string): Jwk {
  const x = b64e(Buffer.from(serverPublicHex.trim(), "hex"));
  const kid = b64e(createHash("sha256").update(`{"crv":"Ed25519","kty":"OKP","x":"${x}"}`).digest());
  return { kty: "OKP", crv: "Ed25519", x, kid, alg: "EdDSA", use: "sig" };
}

/**
 * Verifie un JWT d'acces delivre par un serveur AMTHE : signature EdDSA de sa
 * cle, emetteur, audience, expiration ; et, si donnes, que
 * `authorization_details` couvre `action` et ce montant exact. Ne verifie NI
 * l'usage unique, NI la preuve de possession, NI les arguments : pour cela, le
 * garde AMTHE (`AmtheGuard`).
 */
export function verifyAmtheAccessToken(token: string, serverPublicHex: string,
                                       opts: { audience: string; issuer?: string; action?: string; amount?: string | number; now?: number }): Claims {
  const claims = verifyJwt(token, [serverJwk(serverPublicHex)], {
    issuer: opts.issuer ?? "amthe", audience: opts.audience, now: opts.now, leeway: 5, algs: ["EdDSA"],
  });
  const raw = claims.authorization_details;
  const details = (Array.isArray(raw) ? raw : []).filter((d): d is Record<string, unknown> => isObj(d) && d.type === "amthe_action");
  if (opts.action !== undefined && !details.some((d) => Array.isArray(d.actions) && d.actions.includes(opts.action))) {
    throw new OAuthError("wrong_action");
  }
  if (opts.amount !== undefined) {
    const want = ledgerAmount(opts.amount);
    const same = (v: unknown): boolean => {
      try {
        return (typeof v === "string" || typeof v === "number") && ledgerAmount(v) === want;
      } catch {
        return false;
      }
    };
    if (!details.some((d) => d.amount !== undefined && d.amount !== null && same(d.amount))) throw new OAuthError("wrong_amount");
  }
  return claims;
}
