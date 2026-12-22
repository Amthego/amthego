// Verification d'un jeton d'autorisation par le systeme qui execute
// (specification controle v1, section 7.3). Equivalent de amthe_guard.AmtheGuard.
import { verifyHex, publicKeyFromHex } from "./signing.js";
import { openConnection } from "./agent.js";
import { randomBytes, createHash } from "node:crypto";
import { existsSync, readFileSync, mkdirSync, openSync, writeSync, closeSync, unlinkSync, readdirSync, writeFileSync, renameSync } from "node:fs";
import { join } from "node:path";

/** Preuve qu'un garde detient le jeton (2026-12-18, audit 2) : sha256 hex de sa
 *  signature hex, envoyee avec `consume=true`. L'audit_hash seul ne suffit plus. */
export function consumeProof(signatureHex: string): string {
  return createHash("sha256").update(String(signatureHex ?? "").trim().toLowerCase()).digest("hex");
}

export const AUTHZ_VERSION = "amthe-authz-v1";

export interface AuthorizationToken {
  agent: string;
  action: string;
  request_id: string;
  issued_at: number;
  expires_at: number;
  audit_hash: string;
  signature: string;
  amount?: string | null;
  /** Cle publique de l'agent (2026-12-02), si le jeton est lie a sa cle. */
  agent_key?: string | null;
  /** sha256 du JSON canonique des arguments exacts (2026-12-05, spec 7.8). */
  args_sha256?: string | null;
  /** Version de la politique, mandat et auteur de sa racine (2026-12-05). */
  policy_hash?: string | null;
  mandate?: string | null;
  on_behalf_of?: string | null;
}

export type Verdict =
  | "no_token" | "bad_signature" | "wrong_action" | "wrong_agent" | "wrong_amount"
  | "not_yet_valid" | "expired" | "already_used"
  // Jeton lie a la cle de l'agent (2026-12-02) :
  | "proof_required" | "bad_proof" | "unbound_token"
  // Arguments exacts (2026-12-05) :
  | "wrong_args" | "unbound_args"
  // Verification en direct (specification 7.6) :
  | "revoked" | "stopped" | "unknown" | "status_unavailable" | "policy_changed"
  // Appel signe en HTTP (2026-12-09) :
  | "bad_token" | "bad_body" | "missing_amount"
  // Memoire d'usage sur disque (2026-12-22) :
  | "replay_store_unavailable"
  // Horloge revenue en arriere apres un jeton accepte (2026-12-22) :
  | "clock_went_back"
  // Objet reference fige (2026-12-13) :
  | "snapshot_malformed" | "snapshot_not_checked"
  | `snapshot_${"changed" | "missing" | "unavailable" | "unexpected" | "arg_missing"}:${string}`;

export class Unauthorized extends Error {
  constructor(public readonly reason: Verdict) {
    super(`action refusee : ${reason}`);
  }
}

export function tokenMessage(t: AuthorizationToken): Buffer {
  let text = `${AUTHZ_VERSION}\nagent=${t.agent}\naction=${t.action}\nrequest_id=${t.request_id}\n` +
    `issued_at=${t.issued_at}\nexpires_at=${t.expires_at}\naudit_hash=${t.audit_hash}`;
  if (t.amount !== undefined && t.amount !== null) text += `\namount=${t.amount}`;
  if (t.agent_key !== undefined && t.agent_key !== null) text += `\nagent_key=${t.agent_key}`;
  if (t.args_sha256 !== undefined && t.args_sha256 !== null) text += `\nargs_sha256=${t.args_sha256}`;
  for (const k of ["policy_hash", "mandate", "on_behalf_of"] as const) {
    if (t[k] !== undefined && t[k] !== null) text += `\n${k}=${t[k]}`;
  }
  return Buffer.from(text, "utf8");
}

/** Each field on one line. A value holding a line break could take the place
 *  of the next field in the signed text and keep the signature valid (found
 *  by fuzzing, 2026-12-19): such a token is refused as `bad_signature`. */
export function isSingleLine(t: AuthorizationToken): boolean {
  return [t.agent, t.action, t.request_id, t.audit_hash, t.amount, t.agent_key, t.args_sha256, t.policy_hash,
    t.mandate, t.on_behalf_of].every((v) => v === undefined || v === null || !/[\r\n]/.test(String(v)));
}

export class ArgsError extends Error {}

/** Corps JSON sans ambiguite (2026-12-10) : refuse une cle repetee dans un
 *  meme objet (JSON.parse garde la derniere, d'autres analyseurs la premiere)
 *  et un entier hors de la plage exacte d'un double (arrondi en silence).
 *  Le texte doit deja etre du JSON valide. */
/** Nesting limit of an argument body (2026-12-22, red team): 100 arrays or objects, the same in
 *  the five SDKs (before, Rust refused from 128, Python near 500, Go accepted 1001). */
export const MAX_ARGS_DEPTH = 100;

export function strictJsonCheck(text: string): void {
  const stack: { keys: Set<string> | null; expectKey: boolean }[] = [];
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    const top = stack[stack.length - 1];
    if ((c === "{" || c === "[") && stack.length >= MAX_ARGS_DEPTH) throw new Error("arguments nested deeper than 100 levels");
    if (c === "{") { stack.push({ keys: new Set(), expectKey: true }); i++; }
    else if (c === "[") { stack.push({ keys: null, expectKey: false }); i++; }
    else if (c === "}" || c === "]") { stack.pop(); i++; }
    else if (c === ",") { if (top && top.keys) top.expectKey = true; i++; }
    else if (c === ":") { if (top) top.expectKey = false; i++; }
    else if (c === '"') {
      let j = i + 1;
      while (text[j] !== '"') j += text[j] === "\\" ? 2 : 1;
      if (top && top.keys && top.expectKey) {
        const k = JSON.parse(text.slice(i, j + 1)) as string;
        if (top.keys.has(k)) throw new ArgsError(`cle repetee : ${k}`);
        top.keys.add(k);
      }
      i = j + 1;
    } else if (c === "-" || (c >= "0" && c <= "9")) {
      const m = /^-?\d+(\.\d+)?([eE][+-]?\d+)?/.exec(text.slice(i))!;
      const big = !m[1] && !m[2] ? BigInt(m[0]) : 0n;
      if (big > 2n ** 53n || big < -(2n ** 53n))
        throw new ArgsError(`entier hors de la plage exacte de JSON : ${m[0]}`);
      i += m[0].length;
    } else i++;
  }
}

function canon(v: unknown): string {
  if (v === null || typeof v === "boolean") return JSON.stringify(v);
  if (typeof v === "number") {
    if (!Number.isFinite(v)) throw new ArgsError("nombre non fini");
    // Au-dela de 2^53, refuse quelle que soit l'ecriture (8e18 comme
    // 8000000000000000000), comme les autres SDK (fuzz, 2026-12-19).
    if (Math.abs(v) > 2 ** 53) throw new ArgsError("number beyond 2^53");
    // Un number JavaScript est deja un double (1e21 est un nombre valide) ;
    // un entier ecrit au-dela de 2^53 dans un corps est refuse par strictJsonCheck.
    return JSON.stringify(v);
  }
  if (typeof v === "bigint") throw new ArgsError("bigint");
  if (typeof v === "string") {
    if (/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/.test(v)) throw new ArgsError("texte avec un demi-caractere UTF-16 isole");
    return JSON.stringify(v);
  }
  if (Array.isArray(v)) return "[" + v.map(canon).join(",") + "]";
  if (typeof v === "object") {
    const o = v as Record<string, unknown>;
    // Tri par unites UTF-16 : c'est l'ordre par defaut de sort() en JavaScript.
    const keys = Object.keys(o).filter((k) => o[k] !== undefined).sort();
    return "{" + keys.map((k) => canon(k) + ":" + canon(o[k])).join(",") + "}";
  }
  throw new ArgsError(`type non JSON : ${typeof v}`);
}

/** JSON canonique des arguments d'une action (2026-12-05, spec 7.8) : cles triees
 *  (unites UTF-16), aucun espace, nombres ECMAScript, UTF-8. Identique a
 *  amthe_guard.canonical_args en Python (RFC 8785). */
export function canonicalArgs(args: unknown): Buffer {
  return Buffer.from(canon(args), "utf8");
}

/** Empreinte des arguments exacts, a demander dans le jeton et a verifier avant d'executer. */
export function argsSha256(args: unknown): string {
  return createHash("sha256").update(canonicalArgs(args)).digest("hex");
}

// -- Objet reference fige (2026-12-13), comme amthe_guard.py ---------------
// Un argument est souvent une REFERENCE (numero de facture, chemin). Le jeton
// lie la reference, pas ce qu'elle designe. Celui qui prepare l'appel ajoute
// l'empreinte de l'objet resolu sous `$resolved` ; le systeme vise resout de
// nouveau juste avant d'executer et refuse si l'objet a change. Ferme par defaut.
export const SNAPSHOT_KEY = "$resolved";
export const SNAPSHOT_VERSION = "amthe-snapshot-v1";
export type Resolver = (ref: unknown) => unknown | Promise<unknown>;
export type Resolvers = Record<string, Resolver>;

/** Empreinte d'un objet resolu : octets tels quels, texte en UTF-8, le reste en
 *  JSON canonique. Le type en fait partie. Identique a amthe_guard.snapshot_sha256. */
export function snapshotSha256(value: unknown): string {
  let kind: string, data: Buffer;
  if (value instanceof Uint8Array) { kind = "bytes"; data = Buffer.from(value); }
  else if (typeof value === "string") { kind = "text"; data = Buffer.from(value, "utf8"); }
  else { kind = "json"; data = canonicalArgs(value); }
  return createHash("sha256").update(`${SNAPSHOT_VERSION}\n${kind}\n`).update(data).digest("hex");
}

async function resolveOne(args: Record<string, unknown>, name: string, r: Resolver): Promise<string> {
  if (!Object.prototype.hasOwnProperty.call(args, name)) throw new Unauthorized(`snapshot_arg_missing:${name}`);
  try { return snapshotSha256(await r(args[name])); }
  catch { throw new Unauthorized(`snapshot_unavailable:${name}`); }
}

function resolverNames(resolvers: Resolvers | undefined): string[] {
  const names = resolvers ? Object.keys(resolvers) : [];
  if (!names.length) throw new Error("aucun resolveur");
  return names;
}

/** Copie de `args` avec l'empreinte de chaque objet reference, a lier au jeton. */
export async function withSnapshots(args: Record<string, unknown>, resolvers: Resolvers): Promise<Record<string, unknown>> {
  if (args === null || typeof args !== "object" || Array.isArray(args)) throw new TypeError("les arguments sont un objet JSON");
  if (Object.prototype.hasOwnProperty.call(args, SNAPSHOT_KEY)) throw new Error(`${SNAPSHOT_KEY} est reserve aux empreintes`);
  const snaps: Record<string, string> = {};
  for (const name of resolverNames(resolvers)) snaps[name] = await resolveOne(args, name, resolvers[name]);
  return { ...args, [SNAPSHOT_KEY]: snaps };
}

/** Cote systeme vise : resout de nouveau et compare a l'empreinte liee au jeton.
 *  Rend les arguments SANS `$resolved`. Unauthorized sinon. */
export async function verifySnapshots(args: Record<string, unknown>, resolvers: Resolvers): Promise<Record<string, unknown>> {
  const names = resolverNames(resolvers);
  const snaps = args[SNAPSHOT_KEY];
  if (snaps === undefined) throw new Unauthorized(`snapshot_missing:${names[0]}`);
  if (snaps === null || typeof snaps !== "object" || Array.isArray(snaps)
      || !Object.values(snaps).every((v) => typeof v === "string")) throw new Unauthorized("snapshot_malformed");
  const s = snaps as Record<string, string>;
  for (const name of Object.keys(s)) if (!names.includes(name)) throw new Unauthorized(`snapshot_unexpected:${name}`);
  for (const name of names) {
    if (!Object.prototype.hasOwnProperty.call(s, name)) throw new Unauthorized(`snapshot_missing:${name}`);
    if (await resolveOne(args, name, resolvers[name]) !== s[name]) throw new Unauthorized(`snapshot_changed:${name}`);
  }
  return withoutSnapshots(args);
}

export function withoutSnapshots(args: Record<string, unknown>): Record<string, unknown> {
  const { [SNAPSHOT_KEY]: _drop, ...rest } = args;
  return rest;
}

/** Ce que l'agent signe pour presenter un jeton lie (identique a server_key.rs::proof_message).
 * Version 2 (2026-12-05) : couvre aussi issued_at et expires_at, donc CE jeton-la. */
export function proofMessage(t: AuthorizationToken, body: Buffer | string): Buffer {
  const digest = createHash("sha256").update(typeof body === "string" ? Buffer.from(body, "utf8") : body).digest("hex");
  return Buffer.from(`amthe-proof-v2\nagent=${t.agent}\nrequest_id=${t.request_id}\naudit_hash=${t.audit_hash}\n`
    + `issued_at=${t.issued_at}\nexpires_at=${t.expires_at}\nbody_sha256=${digest}`, "utf8");
}

/** Jeton d'une reponse action_authorization (champs INTENT_PAYLOAD), ou null. */
export function tokenFromFields(f: Record<string, string>): AuthorizationToken | null {
  if (f.decision !== "allowed") return null;
  const need = ["receiver", "action", "request_id", "issued_at", "expires_at", "audit_hash", "authorization"];
  if (need.some((k) => f[k] === undefined)) return null;
  const issued = Number(f.issued_at), expires = Number(f.expires_at);
  if (!Number.isInteger(issued) || !Number.isInteger(expires)) return null;
  return { agent: f.receiver, action: f.action, request_id: f.request_id, issued_at: issued, expires_at: expires,
           audit_hash: f.audit_hash, signature: f.authorization, amount: f.amount ?? null,
           agent_key: f.agent_key ?? null, args_sha256: f.args_sha256 ?? null,
           policy_hash: f.policy_hash ?? null, mandate: f.mandate ?? null, on_behalf_of: f.on_behalf_of ?? null };
}

/** Montant en decimal exact (2026-12-02) : "80" = "80.0" = "8e1", mais
 *  9007199254740993 != 9007199254740992 (plus de virgule flottante). */
/** Trims ASCII spaces only, in linear time (no regex: CodeQL js/polynomial-redos). */
function asciiTrim(s: string): string {
  const sp = (c: number) => c === 32 || c === 9 || c === 10 || c === 13;
  let a = 0, z = s.length;
  while (a < z && sp(s.charCodeAt(a))) a++;
  while (z > a && sp(s.charCodeAt(z - 1))) z--;
  return s.slice(a, z);
}

export function decimal(x: string | number | null | undefined): string | null {
  if (x === null || x === undefined) return null;
  // ASCII spaces only (2026-12-22, red team): trim() also removed a no-break space.
  let s = asciiTrim(String(x));
  let neg = false;
  if (s.startsWith("-")) { neg = true; s = s.slice(1); } else if (s.startsWith("+")) s = s.slice(1);
  const m = /^(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(s);
  if (!m || (m[1] === "" && (m[2] ?? "") === "")) return null;
  const exp = m[3] ? Number(m[3]) : 0;
  if (Math.abs(exp) > 400) return null;
  const digits = m[1] + (m[2] ?? "");
  const point = m[1].length + exp;
  let i: string, f: string;
  if (point <= 0) { i = ""; f = "0".repeat(-point) + digits; }
  else if (point >= digits.length) { i = digits + "0".repeat(point - digits.length); f = ""; }
  else { i = digits.slice(0, point); f = digits.slice(point); }
  i = i.replace(/^0+/, ""); f = trimTrailingZeros(f);
  if (i === "" && f === "") neg = false;
  return `${neg ? "-" : ""}${i || "0"}.${f}`;
}

/** Without a `/0+$/` regex: that one is quadratic on a long run of zeros
 *  followed by another digit (CodeQL js/polynomial-redos, 2026-12-19). */
export function trimTrailingZeros(s: string): string {
  let n = s.length;
  while (n > 0 && s.charCodeAt(n - 1) === 48) n--;
  return s.slice(0, n);
}

export interface GuardOptions {
  skew?: number;
  clock?: () => number; // secondes unix
  /** Serveur AMTHE a interroger avant d'executer (purpose=token_status). */
  online?: { host: string; port: number; timeoutMs?: number };
  /** Refuser les jetons qui ne sont pas lies a la cle de l'agent (2026-12-02). Vrai par defaut depuis 0.2.0. */
  requireProof?: boolean;
  /** Refuser les jetons qui ne fixent pas les arguments exacts (2026-12-05). Vrai par defaut depuis 0.2.0. */
  requireArgs?: boolean;
  /** Secondes pendant lesquelles une etape (agent, request_id) executee reste refusee,
   * au-dela de l'expiration de son jeton (2026-12-15). 86400 par defaut
   * (AMTHE_STEP_MEMORY_SECS). Voir `forget`. */
  stepMemory?: number;
  /** Refuse (`expired`) a token issued more than this many seconds ago, whatever
   * its expiry (2026-12-19). Shortens the window in which an offline guard still
   * accepts a token after a revocation or a stop. 0: no limit (default).
   * AMTHE_TOKEN_MAX_AGE_SECS sets it. */
  maxAge?: number;
  /** A directory where every run step is also recorded as a file created
   * exclusively (2026-12-22, like the Go guard): single use then holds across
   * processes on this machine and after a restart. AMTHE_REPLAY_DIR sets it;
   * "" turns it off. For several machines, use `online`. */
  replayDir?: string;
}

/** AMTHE_GUARD_ONLINE=host:port, like the Python, Rust and Go guards. A value
 *  that cannot be read fails closed: a guard told to check online never runs
 *  offline. */
export function onlineFromEnv(v = process.env.AMTHE_GUARD_ONLINE): { host: string; port: number } | undefined {
  const s = (v ?? "").trim();
  if (!s) return undefined;
  const i = s.lastIndexOf(":");
  const host = i > 0 ? s.slice(0, i) : "127.0.0.1";
  const portText = i >= 0 ? s.slice(i + 1) : s;
  const port = /^[0-9]{1,5}$/.test(portText) ? Number(portText) : NaN;
  if (!(port > 0 && port <= 65535)) return { host: "invalid-AMTHE_GUARD_ONLINE.invalid", port: 1 };
  return { host, port };
}

function replayFile(dir: string, key: string): string {
  return join(dir, createHash("sha256").update(key, "utf8").digest("hex"));
}

/** Comme `env_flag` en Python : 1/true/yes/on -> vrai ; 0/false/no/off -> faux ; sinon `dflt`. */
function envFlag(name: string, dflt: boolean): boolean {
  const v = (process.env[name] ?? "").trim().toLowerCase();
  if (["1", "true", "yes", "on"].includes(v)) return true;
  if (["0", "false", "no", "off"].includes(v)) return false;
  return dflt;
}

// -- Appel signe (2026-12-09) ----------------------------------------------------
// Le corps est le JSON des arguments ; le jeton et la preuve vont dans deux
// en-tetes. Cote agent : `agent.prepareCall` / `sendCall` ; cote systeme vise :
// `guard.execute`. Memes en-tetes et meme encodage que le SDK Python.
export const TOKEN_HEADER = "X-AMTHE-Authorization";
export const PROOF_HEADER = "X-AMTHE-Proof";

const TOKEN_FIELDS = ["agent", "action", "request_id", "issued_at", "expires_at", "audit_hash", "signature", "amount"] as const;
const OPTIONAL_FIELDS = ["agent_key", "args_sha256", "policy_hash", "mandate", "on_behalf_of"] as const;

/** Jeton -> texte pour un en-tete (JSON en base64url). */
export function encodeToken(t: AuthorizationToken): string {
  const d: Record<string, unknown> = {};
  for (const k of TOKEN_FIELDS) d[k] = k === "amount" ? (t.amount ?? null) : t[k];
  for (const k of OPTIONAL_FIELDS) if (t[k] !== undefined && t[k] !== null) d[k] = t[k];
  return Buffer.from(JSON.stringify(d)).toString("base64url");
}

/** Texte d'un en-tete -> jeton ; leve Error si illisible. */
export function decodeToken(text: string): AuthorizationToken {
  const d = JSON.parse(Buffer.from(text.trim(), "base64url").toString("utf8"));
  const str = (k: string) => { if (typeof d[k] !== "string") throw new Error(`champ ${k}`); return d[k] as string; };
  const int = (k: string) => { const n = Number(d[k]); if (!Number.isInteger(n)) throw new Error(`champ ${k}`); return n; };
  const t: AuthorizationToken = { agent: str("agent"), action: str("action"), request_id: str("request_id"),
    issued_at: int("issued_at"), expires_at: int("expires_at"), audit_hash: str("audit_hash"), signature: str("signature"),
    amount: d.amount === undefined || d.amount === null ? null : String(d.amount) };
  for (const k of OPTIONAL_FIELDS) if (d[k] !== undefined && d[k] !== null) t[k] = String(d[k]);
  return t;
}

/** Corps d'un appel signe : le JSON des arguments (un objet). */
export function callBody(args: Record<string, unknown>): Buffer {
  if (args === null || typeof args !== "object" || Array.isArray(args)) throw new TypeError("les arguments d'un appel signe sont un objet JSON");
  return Buffer.from(JSON.stringify(args));
}

/** Un appel pret a envoyer : `body` en corps, `headers` en en-tetes. */
export interface SignedCall {
  action: string;
  args: Record<string, unknown>;
  body: Buffer;
  headers: Record<string, string>;
  token: AuthorizationToken;
}

export type HeaderSource = { get(name: string): string | null } | Record<string, string | string[] | undefined>;

function headerValue(h: HeaderSource | null | undefined, name: string): string | undefined {
  if (!h) return undefined;
  if (typeof (h as { get?: unknown }).get === "function") return (h as { get(n: string): string | null }).get(name) ?? undefined;
  const low = name.toLowerCase();
  for (const [k, v] of Object.entries(h as Record<string, string | string[] | undefined>)) {
    if (k.toLowerCase() === low) return Array.isArray(v) ? v[0] : v;
  }
  return undefined;
}

export class AmtheGuard {
  private readonly keys: string[];
  private readonly skew: number;
  private readonly maxAge: number;
  private readonly clock: () => number;
  // (agent, request_id) -> expires_at ; les jetons expires sont oublies (2026-12-02).
  private used = new Map<string, number>();
  private readonly requireProof: boolean;
  private readonly requireArgs: boolean;
  private readonly stepMemory: number;
  private readonly online?: { host: string; port: number; timeoutMs?: number };
  private readonly replayDir: string;
  private runs = 0;
  /** Heure la plus recente a laquelle un jeton a ete accepte (2026-12-22) : une horloge revenue
   *  plus loin en arriere que `skew` est refusee (`clock_went_back`). Sinon, apres un saut en
   *  avant, le menage de la memoire oubliait des jetons qui redevenaient valides au retour. */
  private latest = 0;

  /** `serverPublicKeyHex` : cle publique du serveur, obtenue HORS BANDE (<base>.server_key.pub). */
  constructor(serverPublicKeyHex: string, opts: GuardOptions = {}) {
    // Plusieurs cles (2026-12-22) : separees par des virgules ou des espaces (rotation de
    // la cle du serveur, plusieurs serveurs). Une signature est valide sous l'une d'elles.
    this.keys = serverPublicKeyHex.trim().split(/[\s,]+/).filter((k) => k);
    if (this.keys.length === 0) publicKeyFromHex("");
    for (const k of this.keys) publicKeyFromHex(k);
    this.skew = opts.skew ?? 5;
    this.clock = opts.clock ?? (() => Date.now() / 1000);
    this.online = opts.online ?? onlineFromEnv();
    this.replayDir = (opts.replayDir ?? process.env.AMTHE_REPLAY_DIR ?? "").trim();
    const mem = opts.stepMemory ?? Number(process.env.AMTHE_STEP_MEMORY_SECS ?? 86400);
    if (!Number.isFinite(mem) || mem < 0) throw new Error("stepMemory : un nombre de secondes >= 0");
    this.stepMemory = mem;
    const age = opts.maxAge ?? Number((process.env.AMTHE_TOKEN_MAX_AGE_SECS ?? "").trim() || 0);
    if (!Number.isFinite(age) || age < 0) throw new Error("maxAge : un nombre de secondes >= 0");
    this.maxAge = age;
    // Ferme par defaut (2026-12-08, 0.2.0), comme le garde Rust : un jeton non
    // lie a la cle de l'agent (unbound_token) ou qui ne fixe pas les arguments
    // exacts (unbound_args) est refuse. Pour les desactiver explicitement :
    // requireProof: false / requireArgs: false, ou AMTHE_REQUIRE_PROOF=0 /
    // AMTHE_REQUIRE_ARGS=0.
    this.requireProof = opts.requireProof ?? envFlag("AMTHE_REQUIRE_PROOF", true);
    this.requireArgs = opts.requireArgs ?? envFlag("AMTHE_REQUIRE_ARGS", true);
  }

  /** Oublie une etape executee (2026-12-15) : a n'utiliser que si l'on SAIT que l'action n'a pas eu lieu. */
  forget(agent: string, requestId: string): void {
    this.used.delete(`${agent}\n${requestId}`);
    if (this.replayDir) {
      try { unlinkSync(replayFile(this.replayDir, `${agent}\n${requestId}`)); } catch { /* absent */ }
    }
  }

  /** Records a run step in `replayDir`; "" when it is new. Synchronous on
   *  purpose: no other run of this process can slip in between. */
  private verifyAny(msg: Uint8Array, signature: string): boolean {
    return this.keys.some((k) => verifyHex(msg, signature, k));
  }

  private claimStep(key: string, keep: number, now: number): "" | "already_used" | "replay_store_unavailable" {
    try {
      mkdirSync(this.replayDir, { recursive: true, mode: 0o700 });
    } catch {
      return "replay_store_unavailable";
    }
    const path = replayFile(this.replayDir, key);
    for (let attempt = 0; attempt < 2; attempt++) {
      let fd: number;
      try {
        fd = openSync(path, "wx", 0o600);
      } catch (e) {
        if ((e as NodeJS.ErrnoException).code !== "EEXIST") return "replay_store_unavailable";
        // Already there: refused, unless its memory has run out.
        let exp = NaN;
        try { exp = Number(readFileSync(path, "utf8").trim()); } catch { /* unreadable: refused */ }
        if (!Number.isFinite(exp) || exp + this.skew >= now) return "already_used";
        try { unlinkSync(path); } catch { /* raced: the next try decides */ }
        continue;
      }
      try {
        writeSync(fd, String(Math.floor(keep)));
        closeSync(fd);
      } catch {
        return "replay_store_unavailable";
      }
      return "";
    }
    return "already_used";
  }

  /** The latest accepted time stored in `replayDir/clock` (0 if none yet), shared with the Go and
   *  Java guards; null if unreadable (refused). */
  private readClock(): number | null {
    let text: string;
    try {
      text = readFileSync(join(this.replayDir, "clock"), "utf8").trim();
    } catch (e) {
      return (e as NodeJS.ErrnoException).code === "ENOENT" ? 0 : null;
    }
    return /^[0-9]{1,16}$/.test(text) ? Number(text) : null;
  }

  /** Replaces `replayDir/clock` whole (write then rename): a reader never sees half a number. */
  private writeClock(now: number): void {
    const tmp = join(this.replayDir, `.clock.${process.pid}.${randomBytes(6).toString("hex")}`);
    try {
      writeFileSync(tmp, String(now), { mode: 0o600 });
      renameSync(tmp, join(this.replayDir, "clock"));
    } catch {
      try { unlinkSync(tmp); } catch { /* absent */ }
    }
  }

  /** Drops step files whose memory has run out. */
  private pruneReplayDir(now: number): void {
    let names: string[];
    try { names = readdirSync(this.replayDir); } catch { return; }
    for (const n of names) {
      if (!/^[0-9a-f]{64}$/.test(n)) continue;
      const p = join(this.replayDir, n);
      try {
        const exp = Number(readFileSync(p, "utf8").trim());
        if (Number.isFinite(exp) && exp + this.skew < now) unlinkSync(p);
      } catch { /* gone or unreadable: kept */ }
    }
  }

  /** Etat du jeton selon le serveur, en direct ; "status_unavailable" sans reponse signee.
   * consume=true (2026-12-05) : le serveur MARQUE le jeton utilise, de facon atomique,
   * et le signe (`consume=true`) : usage unique partage par tous les gardes ; un jeton
   * deja utilise ailleurs donne "already_used". */
  async liveStatus(t: AuthorizationToken, consume = false): Promise<Verdict | "valid"> {
    if (!this.online) return "valid";
    const nonce = randomBytes(16).toString("hex");
    const text = "#!AMTHE v5.0.0 MODE=A\nMETA [encoder=amthe_guard, produced_by=amthe_guard]\n" +
      `INTENT_PAYLOAD [purpose=token_status, sender=amthe_guard, receiver=server, audit_hash=${t.audit_hash}, nonce=${nonce}${consume ? `, consume=true, token_proof=${consumeProof(t.signature)}` : ""}]\n---END---\n`;
    const { host, port, timeoutMs = 5000 } = this.online;
    // Red team 2026-12-22: timeoutMs bounds the WHOLE exchange (before, it was
    // an idle timeout: a hostile server sending one byte at a time held the
    // guard forever), and the answer is at most 64 KiB.
    const raw = await new Promise<string | null>((resolve) => {
      const chunks: Buffer[] = [];
      let size = 0;
      let tail = Buffer.alloc(0);
      let done = false;
      const finish = (v: string | null) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        s.destroy();
        resolve(v);
      };
      const s = openConnection(host, port, () => s.write(text));
      const timer = setTimeout(() => finish(null), timeoutMs);
      s.on("data", (d: Buffer) => {
        chunks.push(d);
        size += d.length;
        const window = Buffer.concat([tail, d]);
        if (window.includes("---END---")) return finish(Buffer.concat(chunks).toString("utf8"));
        if (size > 64 * 1024) return finish(null);
        tail = window.subarray(Math.max(0, window.length - 8));
      });
      s.on("error", () => finish(null));
      s.on("close", () => finish(null));
    });
    if (!raw) return "status_unavailable";
    const line = raw.split("\n").find((l) => l.startsWith("INTENT_PAYLOAD ["));
    if (!line) return "status_unavailable";
    const f: Record<string, string> = {};
    for (const part of line.slice("INTENT_PAYLOAD [".length).replace(/\]$/, "").split(", ")) {
      const i = part.indexOf("=");
      if (i > 0) f[part.slice(0, i).trim()] = part.slice(i + 1).trim();
    }
    if (f.purpose !== "token_status" || f.nonce !== nonce || f.audit_hash !== t.audit_hash) return "status_unavailable";
    if (consume && f.consume !== "true") return "status_unavailable";
    const msg = Buffer.from(`amthe-token-status-v1\naudit_hash=${t.audit_hash}\nstatus=${f.status}\nnonce=${nonce}\nchecked_at=${f.checked_at}`
      + (consume ? "\nconsume=true" : ""), "utf8");
    if (!this.verifyAny(msg, f.signature ?? "")) return "status_unavailable";
    if (f.status === "used") return "already_used";
    return (["valid", "expired", "revoked", "stopped", "unknown", "policy_changed"] as const).find((v) => v === f.status) ?? "status_unavailable";
  }

  /** Leve Unauthorized si le jeton ne permet pas `action` maintenant ; ne le consomme pas. */
  check(t: AuthorizationToken | null | undefined, action: string, agent?: string | null, amount?: string | number | null,
        proof?: string | null, body: Buffer | string = "", args?: unknown): void {
    if (!t) throw new Unauthorized("no_token");
    if (!isSingleLine(t) || !this.verifyAny(tokenMessage(t), t.signature)) throw new Unauthorized("bad_signature");
    if (t.action !== action) throw new Unauthorized("wrong_action");
    if (agent !== undefined && agent !== null && t.agent !== agent) throw new Unauthorized("wrong_agent");
    const tokenHas = t.amount !== undefined && t.amount !== null;
    const execHas = amount !== undefined && amount !== null;
    if (tokenHas || execHas) {
      const a = decimal(amount), b = decimal(t.amount);
      if (a === null || b === null || a !== b) throw new Unauthorized("wrong_amount");
    }
    if (t.agent_key !== undefined && t.agent_key !== null) {
      if (!proof) throw new Unauthorized("proof_required");
      if (!verifyHex(proofMessage(t, body), proof, t.agent_key)) throw new Unauthorized("bad_proof");
    } else if (this.requireProof) {
      throw new Unauthorized("unbound_token");
    }
    // Arguments exacts (2026-12-05) : un jeton pour la commande 42 ne vaut pas pour la 43.
    if (t.args_sha256 !== undefined && t.args_sha256 !== null) {
      let h: string | null = null;
      try { h = args === undefined ? null : argsSha256(args); } catch { h = null; }
      if (h !== t.args_sha256) throw new Unauthorized("wrong_args");
    } else if (this.requireArgs) {
      throw new Unauthorized("unbound_args");
    }
    const now = this.clock();
    if (t.issued_at > now + this.skew) throw new Unauthorized("not_yet_valid");
    if (now > t.expires_at + this.skew || (this.maxAge > 0 && now > t.issued_at + this.maxAge + this.skew)) {
      throw new Unauthorized("expired");
    }
  }

  /** Execute `fn` SEULEMENT avec un jeton valide jamais utilise ; le jeton est consomme avant.
   *  `resolvers` (2026-12-13) : apres la consommation, juste avant `fn`, chaque
   *  reference est resolue de nouveau et comparee a `$resolved` dans `args`. */
  async run<T>(t: AuthorizationToken | null | undefined, action: string, fn: () => T | Promise<T>,
               opts: { agent?: string; amount?: string | number; proof?: string; body?: Buffer | string; args?: unknown;
                       resolvers?: Resolvers } = {}): Promise<T> {
    const hasResolvers = !!opts.resolvers && Object.keys(opts.resolvers).length > 0;
    if (hasResolvers && opts.args === undefined) throw new Error("resolvers demande args");
    this.check(t, action, opts.agent, opts.amount, opts.proof, opts.body ?? "", opts.args);
    const key = `${t!.agent}\n${t!.request_id}`;
    const now = this.clock();
    if (this.used.size > 10000) {
      this.used = new Map([...this.used].filter(([, exp]) => exp + this.skew >= now));
    }
    if (this.used.has(key)) throw new Unauthorized("already_used");
    if (now < this.latest - this.skew) throw new Unauthorized("clock_went_back");
    // Souvenir de l'etape : une reponse perdue puis un nouvel essai apres
    // l'expiration ne doit pas executer l'action une seconde fois (2026-12-15).
    const keep = Math.max(t!.expires_at, now + this.stepMemory);
    if (this.replayDir) {
      const stored = this.readClock();
      if (stored === null) throw new Unauthorized("replay_store_unavailable");
      if (now < stored - this.skew) throw new Unauthorized("clock_went_back");
      if (++this.runs % 1024 === 0) this.pruneReplayDir(now);
      const r = this.claimStep(key, keep, now);
      if (r) throw new Unauthorized(r);
      if (Math.floor(now) > stored) this.writeClock(Math.floor(now));
    }
    this.used.set(key, keep);
    this.latest = Math.max(this.latest, now);
    if (this.online) {
      // Consomme aussi aupres du serveur : usage unique partage (2026-12-05).
      const status = await this.liveStatus(t!, true);
      if (status !== "valid") throw new Unauthorized(status);
    }
    const a = opts.args;
    const isObj = a !== null && typeof a === "object" && !Array.isArray(a);
    if (hasResolvers) {
      if (!isObj) throw new Unauthorized(`snapshot_missing:${Object.keys(opts.resolvers!)[0]}`);
      await verifySnapshots(a as Record<string, unknown>, opts.resolvers!);
    } else if (isObj && Object.prototype.hasOwnProperty.call(a, SNAPSHOT_KEY)) {
      // Une empreinte que personne ne verifie donnerait une fausse assurance.
      throw new Unauthorized("snapshot_not_checked");
    }
    return await fn();
  }

  /** `AmtheGuard.load("amthe_adn.db.server_key.pub")` : depuis un fichier ou en hexadecimal. */
  static load(key: string, opts: GuardOptions = {}): AmtheGuard {
    return new AmtheGuard(existsSync(key) ? readFileSync(key, "utf8").trim() : key.trim(), opts);
  }

  /** Le systeme vise, en un appel (2026-12-09) : jeton et preuve dans les en-tetes,
   *  arguments dans le corps JSON ; tout est verifie (signature, action, agent,
   *  montant `args[amountArg]`, arguments exacts, preuve de la cle de l'agent,
   *  temps, usage unique), puis `fn(args)` est appelee. Leve Unauthorized sinon.
   *
   *    const out = await guard.execute(req.headers, body, "refund_order",
   *                                    (a) => refund(a.order_id, a.amount), { amountArg: "amount" });
   */
  async execute<T>(headers: HeaderSource, body: Buffer | string, action: string,
                   fn: (args: Record<string, unknown>) => T | Promise<T>,
                   opts: { amountArg?: string; agent?: string; resolvers?: Resolvers } = {}): Promise<T> {
    const raw = headerValue(headers, TOKEN_HEADER);
    if (!raw) throw new Unauthorized("no_token");
    let token: AuthorizationToken;
    try { token = decodeToken(raw); } catch { throw new Unauthorized("bad_token"); }
    const bytes = typeof body === "string" ? Buffer.from(body) : body;
    let args: unknown;
    try {
      const text = bytes.length ? bytes.toString("utf8") : "{}";
      args = JSON.parse(text);
      strictJsonCheck(text);
    } catch { throw new Unauthorized("bad_body"); }
    if (args === null || typeof args !== "object" || Array.isArray(args)) throw new Unauthorized("bad_body");
    const a = args as Record<string, unknown>;
    let amount: string | number | undefined;
    if (opts.amountArg !== undefined) {
      if (!(opts.amountArg in a)) throw new Unauthorized("missing_amount");
      amount = a[opts.amountArg] as string | number;
    }
    // `fn` recoit les arguments sans `$resolved` (2026-12-13).
    return await this.run(token, action, () => fn(withoutSnapshots(a)),
      { agent: opts.agent, amount, proof: headerValue(headers, PROOF_HEADER), body: bytes, args: a, resolvers: opts.resolvers });
  }
}
