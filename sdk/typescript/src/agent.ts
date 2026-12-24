// Agent AMTHE : identite Ed25519, enregistrement, autorisation avant d'agir,
// politique. Meme fichier de cle que le SDK Python (~/.amthe/agent_<nom>.key,
// 32 octets bruts) : un agent garde la meme identite dans les deux langages.
import { connect, type Socket } from "node:net";
import { connect as tlsConnect } from "node:tls";
import { randomBytes, randomUUID, createHash, createPrivateKey } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync, existsSync, chmodSync, statSync, openSync, fstatSync, fchmodSync, closeSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { KeyObject } from "node:crypto";
import { render, parse, first, type Block, type Fields, type Message } from "./wire.js";
import { sign } from "node:crypto";
import { generatePrivateKey, privateKeyFromRaw, publicHex, rawPrivate, signMessage, signingBytes, verifyHex } from "./signing.js";
import { tokenFromFields, proofMessage, canonicalArgs, encodeToken, callBody, TOKEN_HEADER, PROOF_HEADER, withSnapshots, type Resolvers, type AuthorizationToken, type SignedCall } from "./guard.js";
import { treeToRelations, relationsToTree, treeHash, type Json } from "./tree.js";
import { decode as decodeCompact, policyToCompact, policyToSymbols, type PolicyView } from "./compact.js";

// Cle d'agent chiffree (2026-12-03), meme format que le SDK Python : PEM
// PKCS#8 chiffre avec AMTHE_KEY_PASSPHRASE (ou le fichier
// AMTHE_KEY_PASSPHRASE_FILE). Sans phrase secrete : 32 octets bruts, mode 0600.
export function keyPassphrase(): string | undefined {
  const p = process.env.AMTHE_KEY_PASSPHRASE;
  if (p) return p;
  const f = process.env.AMTHE_KEY_PASSPHRASE_FILE;
  return f ? readFileSync(f, "utf8").trim() || undefined : undefined;
}

export function readPrivateKeyFile(file: string): KeyObject {
  // One descriptor for the check, the fix and the read (CodeQL js/file-system-race).
  const fd = openSync(file, "r");
  let data: Buffer;
  try {
    try {
      if ((fstatSync(fd).mode & 0o077) !== 0) fchmodSync(fd, 0o600);
    } catch { /* systeme sans droits POSIX */ }
    data = readFileSync(fd);
  } finally {
    closeSync(fd);
  }
  if (data.subarray(0, 37).toString() === "-----BEGIN ENCRYPTED PRIVATE KEY-----") {
    const passphrase = keyPassphrase();
    if (!passphrase) throw new Error(`${file} est chiffree : definir AMTHE_KEY_PASSPHRASE ou AMTHE_KEY_PASSPHRASE_FILE`);
    return createPrivateKey({ key: data, format: "pem", passphrase });
  }
  return privateKeyFromRaw(data);
}

export function encodePrivateKey(key: KeyObject): Buffer {
  const passphrase = keyPassphrase();
  if (!passphrase) return rawPrivate(key);
  return Buffer.from(key.export({ format: "pem", type: "pkcs8", cipher: "aes-256-cbc", passphrase }) as string);
}


export interface Response {
  raw: string;
  blocks: Block[];
  meta: Fields;
  intent: Fields;
  audit: Fields;
}

export class ActionDenied extends Error {
  /** Texte des regles en cause, tel qu'on les ecrit (`MAY pay_invoice <=500`),
   *  avec `forbidden` et `conditions_not_met` (serveur 0.2.16 et plus). */
  public readonly ruleText?: string;
  constructor(public readonly action: string, public readonly reason: string, public readonly rule?: string, ruleText?: string) {
    const shown = ruleText || rule;
    super(`action '${action}' refused: ${reason}` + (shown ? ` (${shown})` : ""));
    this.ruleText = ruleText || undefined;
  }
}

/** `, rule "MAY pay_invoice <=500"` (le texte, quand le serveur le donne),
 *  sinon `, rule MUST_NOT`, sinon rien. Identique dans tous les SDK. */
export function shownRule(rule?: string, ruleText?: string): string {
  if (ruleText) return `, rule ${JSON.stringify(ruleText)}`;
  return rule ? `, rule ${rule}` : "";
}

/** La politique publiee n'a pas de recu valide : elle n'est peut-etre pas en vigueur. */
export class PolicyNotConfirmed extends Error {
  constructor(public readonly reason: string, public readonly response?: Response) {
    super(`politique non confirmee : ${reason}`);
  }
}

/** L'action demande l'accord signe d'un approbateur humain (specification 7.5). */
export class ApprovalRequired extends ActionDenied {
  constructor(action: string, reason: string, public readonly approvalId?: string) {
    super(action, reason, "approval");
  }
}

/** Revocation, inscription de cle ou arret d'urgence refuse par le serveur. */
/** Resultat de `replayDecision` (section 8.2.1). */
export interface DecisionReplay {
  verdict: string;
  why: string;
  seq: string;
  auditHash: string;
  agent: string;
  action: string;
  amount: string;
  at: string;
  recorded: Fields;
  then: Fields;
  today: Fields;
  /** Ce qui a change depuis : rules | settings | both | none. */
  changed: string;
  /** "false" : decision d'avant l'inscription des reglages (ceux d'aujourd'hui tiennent lieu). */
  settingsRecorded: string;
}

/** Une decision d'un rejeu en lot (`replayDecisions`). */
export interface ReplayedDecision {
  seq: string;
  auditHash: string;
  agent: string;
  action: string;
  amount: string;
  at: string;
  verdict: string;
  why: string;
  changed: string;
  /** allowed | denied */
  recorded: string;
  then: string;
  today: string;
  todayReason: string;
  todayRuleText?: string;
}

/** Rejeu en lot : decisions montrees et suite (`nextSeq` null si fini). */
export interface DecisionsReplayed {
  scanned: number;
  shown: number;
  nextSeq: number | null;
  decisions: ReplayedDecision[];
}

/** Empreinte d'un resultat d'execution : octets tels quels, texte en UTF-8, autre valeur en JSON canonique. */
export function resultSha256(result: unknown): string {
  const data = Buffer.isBuffer(result) || result instanceof Uint8Array ? Buffer.from(result as Uint8Array)
    : typeof result === "string" ? Buffer.from(result, "utf8") : canonicalArgs(result);
  return createHash("sha256").update(data).digest("hex");
}

/** Octets d'un recu d'execution signes par le serveur (spec 7.11). */
export function executionReceiptMessage(f: Fields): string {
  let m = `amthe-execution-receipt-v1\naudit_hash=${f.audit_hash}\nagent=${f.agent}\naction=${f.action}`;
  if (f.request_id) m += `\nrequest_id=${f.request_id}`;
  m += `\nexecutor=${f.executor}\nstatus=${f.status}`;
  if (f.result_sha256) m += `\nresult_sha256=${f.result_sha256.toLowerCase()}`;
  if (f.detail) m += `\ndetail=${f.detail}`;
  return m + `\nrecorded_at=${f.recorded_at}`;
}

/** Octets d'une entree du grand livre signes par le serveur (docs/GRAND_LIVRE_SPEC.md). */
export function ledgerMessage(f: Fields): string {
  let m = `amthe-ledger-entry-v1\nledger_ref=${f.ledger_ref}\nsource=${f.source}`;
  for (const k of ["audit_hash", "agent"]) if (f[k]) m += `\n${k}=${f[k]}`;
  m += `\naction=${f.action}\nstatus=${f.status}`;
  for (const k of ["amount", "currency"]) if (f[k]) m += `\n${k}=${f[k]}`;
  if (f.payee_arg && f.payee_sha256) m += `\npayee_arg=${f.payee_arg}\npayee_sha256=${f.payee_sha256}\npayee_checked=${f.payee_checked}`;
  return m + `\nverdict=${f.verdict}\nrecorded_at=${f.recorded_at}`;
}

function checkServerSigned(what: string, msg: string, hashField: string | undefined, hashName: string, sig: string | undefined, serverKey: string): void {
  if (hashField !== undefined && "sha256:" + createHash("sha256").update(msg).digest("hex") !== hashField) {
    throw new ControlDenied(what, hashName);
  }
  if (!verifyHex(Buffer.from(msg), sig ?? "", serverKey.trim())) throw new ControlDenied(what, "bad_server_signature");
}

/** Verifie un recu d'execution : empreinte et signature du serveur. Leve ControlDenied sinon. */
export function verifyExecutionReceipt(f: Fields, serverKey: string): void {
  checkServerSigned("execution_receipt", executionReceiptMessage(f), f.receipt_hash ?? "", "bad_receipt_hash", f.server_signature, serverKey);
}

/** Verifie un verdict du grand livre : empreinte et signature du serveur. Leve ControlDenied sinon. */
export function verifyLedgerEntry(f: Fields, serverKey: string): void {
  checkServerSigned("ledger_entry", ledgerMessage(f), f.entry_hash ?? "", "bad_entry_hash", f.server_signature, serverKey);
}

/** Montant envoye au grand livre, sans arrondi : la forme decimale exacte, sans zeros inutiles. */
export function ledgerAmount(x: string | number): string {
  if (typeof x === "number" && !Number.isFinite(x)) throw new Error(`montant invalide : ${x}`);
  const s = String(x).trim();
  const m = /^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(s);
  if (!m || (!m[2] && !m[3]) || Math.abs(Number(m[4] || 0)) > 1000) throw new Error(`montant invalide : ${JSON.stringify(x)}`);
  let digits = (m[2] || "") + (m[3] || "");
  let point = (m[2] || "").length + Number(m[4] || 0);
  if (point < 0) {
    digits = "0".repeat(-point) + digits;
    point = 0;
  }
  if (point > digits.length) digits += "0".repeat(point - digits.length);
  // Loops, not /0+$/: linear on a long run of zeros (CodeQL js/polynomial-redos).
  let a = 0;
  while (a < point && digits[a] === "0") a++;
  let b = digits.length;
  while (b > point && digits[b - 1] === "0") b--;
  const int = digits.slice(a, point) || "0";
  const frac = digits.slice(point, b);
  const out = frac ? `${int}.${frac}` : int;
  return out === "0" || m[1] !== "-" ? out : "-" + out;
}

type TokenRef = AuthorizationToken | string;
const auditHashOf = (t: TokenRef): string => (typeof t === "string" ? t : t.audit_hash);

export class ControlDenied extends Error {
  constructor(public readonly request: string, public readonly reason: string, public readonly response?: Response) {
    super(`${request} refuse : ${reason}`);
  }
}

/** Message signe d'un recu (specification controle v1, section 6.4). */
export function receiptMessage(sender: string, policySeq: string, requestHash: string, auditHash: string): Buffer {
  return Buffer.from(`amthe-receipt-v1\nsender=${sender}\npolicy_seq=${policySeq}\nrequest_hash=${requestHash}\naudit_hash=${auditHash}`, "utf8");
}

/** Le recu de `r` s'il est valide pour le message `m` sous la cle du serveur, sinon null. */
export function verifyReceipt(r: Response, m: Message, serverPublicKeyHex: string): Fields | null {
  const rc = first(r.blocks, "RECEIPT");
  const want = "sha256:" + createHash("sha256").update(signingBytes(m)).digest("hex");
  if (!rc.signature || rc.sender !== m.intent.sender || rc.policy_seq !== m.intent.policy_seq || rc.request_hash !== want) return null;
  return verifyHex(receiptMessage(rc.sender, rc.policy_seq, want, rc.audit_hash ?? ""), rc.signature, serverPublicKeyHex) ? rc : null;
}

export interface AgentOptions {
  host?: string;
  port?: number;
  /** Cle privee (32 octets) ; sinon lue ou creee dans `keyFile`. */
  privateKey?: Uint8Array;
  keyFile?: string;
  timeoutMs?: number;
}

/** Connexion au serveur AMTHE : en TLS si `AMTHE_TLS_CA_PATH` est defini (comme le
 *  SDK Python, 2026-12-02), avec `AMTHE_TLS_SERVER_NAME` (defaut localhost) et, en
 *  TLS mutuel, `AMTHE_TLS_CLIENT_CERT_PATH` / `AMTHE_TLS_CLIENT_KEY_PATH`. Sinon TCP. */
export function openConnection(host: string, port: number, onReady: () => void): Socket {
  const ca = process.env.AMTHE_TLS_CA_PATH;
  if (!ca) {
    const sock = connect({ host, port });
    sock.on("connect", onReady);
    return sock;
  }
  const cert = process.env.AMTHE_TLS_CLIENT_CERT_PATH, key = process.env.AMTHE_TLS_CLIENT_KEY_PATH;
  const sock = tlsConnect({
    host, port, ca: readFileSync(ca), servername: process.env.AMTHE_TLS_SERVER_NAME ?? "localhost",
    minVersion: "TLSv1.2", rejectUnauthorized: true,
    ...(cert && key ? { cert: readFileSync(cert), key: readFileSync(key) } : {}),
  });
  sock.on("secureConnect", onReady);
  return sock;
}

export function sendRaw(text: string, host = "127.0.0.1", port = 5050, timeoutMs = 30000): Promise<string> {
  return new Promise((resolve, reject) => {
    const sock = openConnection(host, port, () => sock.write(text));
    let buf = "";
    const timer = setTimeout(() => { sock.destroy(); reject(new Error("pas de reponse du serveur AMTHE")); }, timeoutMs);
    sock.setEncoding("utf8");
    sock.on("data", (d: string) => {
      buf += d;
      if (buf.includes("---END---")) { clearTimeout(timer); sock.end(); resolve(buf); }
    });
    sock.on("error", (e) => { clearTimeout(timer); reject(e); });
    sock.on("close", () => { clearTimeout(timer); if (!buf.includes("---END---")) reject(new Error("connexion fermee sans ---END---")); });
  });
}

export function toResponse(raw: string): Response {
  const blocks = parse(raw);
  return { raw, blocks, meta: first(blocks, "META"), intent: first(blocks, "INTENT_PAYLOAD"), audit: first(blocks, "AUDIT") };
}

export class AmtheAgent {
  readonly publicKey: string;
  registered = false;
  private readonly key: KeyObject;
  private readonly host: string;
  private readonly port: number;
  private readonly timeoutMs: number;
  private readonly seqFile: string;

  constructor(readonly name: string, opts: AgentOptions = {}) {
    this.host = opts.host ?? process.env.AMTHE_HOST ?? "127.0.0.1";
    this.port = opts.port ?? Number(process.env.AMTHE_PORT ?? 5050);
    this.timeoutMs = opts.timeoutMs ?? 30000;
    this.seqFile = (opts.keyFile ?? join(homedir(), ".amthe", `agent_${name}.key`)).replace(/\.key$/, "") + ".seq";
    if (opts.privateKey) {
      this.key = privateKeyFromRaw(opts.privateKey);
    } else {
      const file = opts.keyFile ?? join(homedir(), ".amthe", `agent_${name}.key`);
      if (existsSync(file)) {
        this.key = readPrivateKeyFile(file);
      } else {
        this.key = generatePrivateKey();
        mkdirSync(join(file, ".."), { recursive: true, mode: 0o700 });
        try {
          // "wx" (O_EXCL), as in Python: never follows a link put there since
          // the check above, never overwrites a key (CodeQL js/file-system-race).
          writeFileSync(file, encodePrivateKey(this.key), { mode: 0o600, flag: "wx" });
          chmodSync(file, 0o600);
        } catch (e) {
          if ((e as NodeJS.ErrnoException).code !== "EEXIST") throw e;
          this.key = readPrivateKeyFile(file);
        }
      }
    }
    this.publicKey = publicHex(this.key);
  }

  /** Message signe : signe exactement ce qui est envoye. */
  message(purpose: string, relations: Fields[] = [], intent: Fields = {}, receiver = "server"): Message {
    const m: Message = {
      version: "v5.0.0", mode: "A",
      meta: { encoder: "amthe-ts", produced_by: "amthe-ts", public_key: this.publicKey },
      intent: { purpose, sender: this.name, receiver, ...intent },
      relations,
    };
    // Identifiant unique (2026-12-03) : sans lui, un message identique a un
    // ancien (fait redeclare) etait pris pour un renvoi et ignore.
    if (m.intent.request_id === undefined && m.intent.msg_id === undefined) {
      m.intent.msg_id = randomUUID().replace(/-/g, "");
    }
    m.intent.signature = signMessage(m, this.key);
    return m;
  }

  async send(purpose: string, relations: Fields[] = [], intent: Fields = {}, receiver = "server"): Promise<Response> {
    return toResponse(await sendRaw(render(this.message(purpose, relations, intent, receiver)), this.host, this.port, this.timeoutMs));
  }

  /** agent_register auto-signe ; true si accepte. */
  async register(): Promise<boolean> {
    if (this.registered) return true;
    const r = await this.send("agent_register", [], { name: this.name, capabilities: "communication" });
    this.registered = r.intent.purpose === "agent_register_ack";
    return this.registered;
  }

  async sendRelations(relations: Fields[], receiver = "server"): Promise<Response> {
    return this.send("inform", relations, {}, receiver);
  }

  /** Demande au serveur, AVANT d'agir, si `action` est permise. `extra.jwt` :
   *  le meme jeton aussi en JWT d'acces OAuth, pour `extra.audience`. */
  async requestAction(action: string, amount?: string | number, approvalId?: string,
                      bindKey = false, args?: unknown, mandate?: string, bindPolicy = false,
                      extra: { jwt?: boolean; audience?: string; requestId?: string; resource?: string } = {}): Promise<{ allowed: boolean; response: Response }> {
    const intent: Fields = { action, request_id: extra.requestId ?? randomUUID().replace(/-/g, "") };
    if (extra.requestId) intent.msg_id = randomUUID().replace(/-/g, "");
    if (extra.jwt) {
      intent.jwt = "true";
      if (extra.audience) intent.audience = extra.audience;
    }
    if (extra.resource !== undefined) intent.resource = extra.resource;
    if (amount !== undefined) intent.amount = String(amount);
    if (approvalId) intent.approval_id = approvalId;
    if (bindKey) intent.bind_key = "true";
    if (mandate) intent.mandate = mandate;
    if (bindPolicy) intent.bind_policy = "true";
    if (args !== undefined) {
      // Arguments exacts (2026-12-05, spec 7.8) : le jeton ne vaudra que pour eux.
      const canon = canonicalArgs(args);
      intent.args_sha256 = createHash("sha256").update(canon).digest("hex");
      if (canon.length <= 16384) intent.args_b64 = canon.toString("base64url");
    }
    const response = await this.send("action_request", [], intent);
    // Politique du vide (2026-12-03) : un « allowed » sans son jeton signe n'en est pas un.
    return { allowed: response.intent.decision === "allowed" && !!response.intent.authorization, response };
  }

  /** Jeton signe par le serveur pour `action` (et ce montant) ; leve ActionDenied sinon. */
  async authorize(action: string, amount?: string | number,
                  opts: { approvalId?: string; waitMs?: number; pollMs?: number; bindKey?: boolean; args?: unknown; mandate?: string; bindPolicy?: boolean } = {}): Promise<AuthorizationToken> {
    let approvalId = opts.approvalId;
    // Jeton lie a la cle de l'agent (2026-12-02) : presenter ensuite `agent.prove(token, corps)`.
    const bind = opts.bindKey ?? ["1", "true"].includes((process.env.AMTHE_BIND_TOKENS ?? "").toLowerCase());
    let { allowed, response } = await this.requestAction(action, amount, approvalId, bind, opts.args, opts.mandate, opts.bindPolicy ?? false);
    const deadline = Date.now() + (opts.waitMs ?? 0);
    const waiting = () => ["approval_required", "approval_pending"].includes(response.intent.reason ?? "");
    while (!allowed && waiting() && Date.now() < deadline) {
      approvalId = response.intent.approval_id ?? approvalId;
      await new Promise((r) => setTimeout(r, opts.pollMs ?? 2000));
      ({ allowed, response } = await this.requestAction(action, amount, approvalId, bind, opts.args, opts.mandate, opts.bindPolicy ?? false));
    }
    const token = allowed ? tokenFromFields(response.intent) : null;
    if (!token) {
      const reason = response.intent.reason ?? response.intent.purpose ?? "refuse";
      if (waiting()) throw new ApprovalRequired(action, reason, response.intent.approval_id ?? approvalId);
      throw new ActionDenied(action, reason, response.intent.rule, response.intent.rule_text);
    }
    return token;
  }

  /** Preuve de possession d'un jeton lie (2026-12-02) : signature, par la cle de
   *  l'agent, du jeton et du corps de la requete envoyee au systeme vise. */
  prove(token: AuthorizationToken, body: Buffer | string = ""): string {
    return sign(null, proofMessage(token, body), this.key).toString("hex");
  }

  /** Le plus simple cote agent (2026-12-09) : jeton pour `action` avec ces
   *  arguments exacts, lie a la cle de l'agent, et un appel pret a envoyer
   *  (`call.body`, `call.headers`), que le systeme vise verifie avec
   *  `guard.execute`. Leve ActionDenied si refuse.
   *
   *    const call = await bot.prepareCall("refund_order", { order_id: 42, amount: 80 }, { amountArg: "amount" });
   *    await fetch(url, { method: "POST", body: call.body, headers: call.headers });
   */
  async prepareCall(action: string, args: Record<string, unknown>,
                    opts: { amountArg?: string; amount?: string | number; mandate?: string; resolvers?: Resolvers } = {}): Promise<SignedCall> {
    // `resolvers` (2026-12-13) : l'empreinte de chaque objet reference est liee
    // au jeton (`$resolved`), et le systeme vise la verifie avant d'executer.
    if (opts.resolvers && Object.keys(opts.resolvers).length) args = await withSnapshots(args, opts.resolvers);
    const body = callBody(args);
    let amount = opts.amount;
    if (opts.amountArg !== undefined) {
      if (!(opts.amountArg in args)) throw new Error(`argument de montant absent : ${opts.amountArg}`);
      amount = args[opts.amountArg] as string | number;
    }
    const token = await this.authorize(action, amount, { bindKey: true, args, mandate: opts.mandate });
    const headers = { "Content-Type": "application/json", [TOKEN_HEADER]: encodeToken(token), [PROOF_HEADER]: this.prove(token, body) };
    return { action, args: { ...args }, body, headers, token };
  }

  /** `prepareCall`, puis POST de l'appel a `url` ; rend la reponse `fetch`.
   *  ActionDenied si refuse : rien n'est envoye. */
  async sendCall(url: string, action: string, args: Record<string, unknown>,
                 opts: { amountArg?: string; amount?: string | number; mandate?: string; resolvers?: Resolvers } = {}): Promise<globalThis.Response> {
    const call = await this.prepareCall(action, args, opts);
    return await fetch(url, { method: "POST", body: new Uint8Array(call.body), headers: call.headers });
  }

  /** Approbateur : demandes en attente. */
  async pendingApprovals(): Promise<Fields[]> {
    const r = await this.send("approval_list", [], { request_id: randomUUID().replace(/-/g, "") });
    if (r.intent.purpose !== "approvals") throw new ControlDenied("approval_list", r.intent.reason ?? r.intent.purpose ?? "refuse", r);
    return r.blocks.filter((b) => b.name === "APPROVAL").map((b) => b.fields);
  }

  /** Approbateur : accord signe (une demande, une fois). */
  approve(approvalId: string, reason?: string): Promise<Fields> {
    return this.control("approval_decision", { approval_id: approvalId, decision: "approve", reason });
  }

  /** Approbateur : refus. */
  reject(approvalId: string, reason?: string): Promise<Fields> {
    return this.control("approval_decision", { approval_id: approvalId, decision: "reject", reason });
  }

  /** Execute `fn` seulement si `action` est permise. */
  async act<T>(action: string, fn: () => T | Promise<T>, amount?: string | number): Promise<T> {
    await this.authorize(action, amount);
    return await fn();
  }

  /** Sequence strictement croissante, partagee avec le SDK Python (meme fichier). */
  private nextSeq(): string {
    // Read without a prior existsSync check (CodeQL js/file-system-race).
    let last = 0n;
    try {
      last = BigInt(readFileSync(this.seqFile, "utf8").trim() || "0");
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code !== "ENOENT") throw e;
    }
    const now = BigInt(Date.now()) * 1000n;
    const seq = now > last ? now : last + 1n;
    mkdirSync(join(this.seqFile, ".."), { recursive: true });
    writeFileSync(this.seqFile, seq.toString());
    return seq.toString();
  }

  /**
   * Publie des regles et VERIFIE qu'elles sont en vigueur (section 6.4) : `policy_seq`
   * croissant, puis recu signe par le serveur pour CE message exact. Sans recu valide,
   * renvoie jusqu'a `attempts` fois, puis leve PolicyNotConfirmed. Retourne le recu.
   */
  async publishPolicy(relations: Fields[], serverPublicKeyHex: string, attempts = 3): Promise<Fields> {
    let last: [string, Response?] = ["aucun essai"];
    for (let i = 0; i < Math.max(1, attempts); i++) {
      const m = this.message("inform", relations, { policy_seq: this.nextSeq() });
      let r: Response;
      try {
        r = toResponse(await sendRaw(render(m), this.host, this.port, this.timeoutMs));
      } catch (e) {
        last = [`envoi impossible : ${(e as Error).message}`];
        continue;
      }
      const rc = verifyReceipt(r, m, serverPublicKeyHex.trim());
      if (rc) return rc;
      last = [r.meta.status === "error" ? (r.intent.purpose ?? "refuse") : "recu absent ou invalide", r];
    }
    throw new PolicyNotConfirmed(...last);
  }

  private async control(purpose: string, fields: Record<string, string | undefined>): Promise<Fields> {
    const intent: Fields = { policy_seq: this.nextSeq() };
    for (const [k, v] of Object.entries(fields)) if (v !== undefined) intent[k] = v;
    const r = await this.send(purpose, [], intent);
    const done: Record<string, string> = {
      key_revoke: "key_revoked", key_enroll: "key_enrolled", emergency_stop: "emergency_stop_set", approval_decision: "approval_recorded",
      mandate_grant: "mandate_recorded", mandate_revoke: "mandate_revoked", agent_sponsor: "agent_sponsored",
      execution_receipt: "execution_recorded", ledger_entry: "ledger_recorded", evidence: "evidence_recorded",
    };
    if (r.intent.purpose !== done[purpose]) {
      throw new ControlDenied(purpose, r.intent.reason ?? r.intent.purpose ?? "refuse", r);
    }
    return r.intent;
  }

  /** Revoque une cle pour toujours (par defaut la cle actuelle de cet agent). Un auteur de politique peut revoquer celle de tout agent. */
  /** Mandat signe (2026-12-05, spec 7.9) : intention humaine (AMTHE_PRINCIPALS) ou
   *  delegation a portee reduite. Renvoie l'identifiant, a citer dans `authorize(..., { mandate })`. */
  async grantMandate(holder: string, actions: string[], opts: { expiresIn?: number; maxAmount?: string | number;
                     uses?: number; parent?: string; args?: unknown; text?: string; id?: string } = {}): Promise<string> {
    const id = opts.id ?? "m" + randomUUID().replace(/-/g, "");
    await this.control("mandate_grant", {
      mandate_id: id, holder, actions: actions.join("|"),
      expires_at: String(Math.floor(Date.now() / 1000) + (opts.expiresIn ?? 3600)),
      max_amount: opts.maxAmount === undefined ? undefined : String(opts.maxAmount),
      uses: opts.uses === undefined ? undefined : String(opts.uses),
      parent: opts.parent,
      args_sha256: opts.args === undefined ? undefined : createHash("sha256").update(canonicalArgs(opts.args)).digest("hex"),
      text_sha256: opts.text === undefined ? undefined : createHash("sha256").update(opts.text, "utf8").digest("hex"),
    });
    return id;
  }

  revokeMandate(mandateId: string): Promise<Fields> {
    return this.control("mandate_revoke", { mandate_id: mandateId });
  }

  /** Parrain (2026-12-05) : repondre de `agent` pendant `days` jours. */
  sponsor(agent: string, days?: number): Promise<Fields> {
    return this.control("agent_sponsor", { agent, days: days === undefined ? undefined : String(days) });
  }

  revokeKey(opts: { agent?: string; publicKey?: string; reason?: string } = {}): Promise<Fields> {
    return this.control("key_revoke", { agent: opts.agent, public_key: opts.publicKey, reason: opts.reason });
  }

  /** Auteur de politique : autorise `agent`, dont la cle est revoquee, a se reenregistrer avec `publicKey`. */
  enrollKey(agent: string, publicKey: string): Promise<Fields> {
    return this.control("key_enroll", { agent, public_key: publicKey });
  }

  /** Auteur de politique : arrete (on) ou relance (off) les actions ; scope "all", "agent:<nom>" ou "action:<motif>". */
  emergencyStop(scope = "all", on = true, reason?: string): Promise<Fields> {
    return this.control("emergency_stop", { scope, state: on ? "on" : "off", reason });
  }

  // -- Arbres (donnees imbriquees), 2026-11-25 : memes relations que le SDK Python.
  /** Envoie un document JSON imbrique ; renvoie [treeId, reponse]. source/nonce : voir commitTree. */
  async sendTree(receiver: string, tree: Json, treeId?: string, opts: { source?: string; nonce?: string } = {}): Promise<[string, Response]> {
    const id = treeId ?? `tree_${randomUUID().replace(/-/g, "").slice(0, 12)}`;
    return [id, await this.sendRelations(treeToRelations(tree, id, opts), receiver)];
  }

  /** La SOURCE s'engage sur un arbre (empreinte signee, avec un sel) ; renvoie [sel, reponse]. */
  async commitTree(tree: Json, treeId: string): Promise<[string, Response]> {
    const nonce = randomBytes(16).toString("hex");
    const digest = treeHash(treeToRelations(tree, treeId, { source: this.name, nonce }), treeId);
    return [nonce, await this.sendRelations([{ type: "tree_commit", subject: treeId, object: digest }])];
  }

  /** Relit un arbre (sa derniere version, ou celle qui se reclame de `source`). */
  async fetchTree(treeId: string, source?: string): Promise<Json> {
    const intent: Fields = { tree: treeId, request_id: randomUUID().replace(/-/g, "") };
    if (source) intent.source = source;
    const r = await this.send("tree_query", [], intent);
    if (r.intent.purpose !== "tree") throw new Error(`arbre refuse : ${r.intent.reason ?? r.intent.purpose}`);
    return relationsToTree(r.blocks.filter((b) => b.name === "RELATION").map((b) => b.fields), treeId);
  }

  /** Politique effective ecrite pour un modele : "compact" ou "symboles" (la plus courte). */
  async policyText(fmt: "compact" | "symboles" = "symboles"): Promise<string> {
    const p = await this.policy();
    const view: PolicyView = { default: p.summary.default ?? "allow", required: [], permitted: [], forbidden: [], ignored: p.ignored };
    for (const r of p.rules) {
      const { decision, ...rest } = r;
      (decision === "required" ? view.required! : decision === "permitted" ? view.permitted! : view.forbidden!).push(rest);
    }
    return fmt === "compact" ? policyToCompact(view) : policyToSymbols(view);
  }

  /** Relations ecrites en AMTHE compact (par un modele), relues sans rien deviner, signees, envoyees. */
  async sendCompact(receiver: string, text: string): Promise<Response> {
    return this.sendRelations(decodeCompact(text), receiver);
  }

  /** Preuve sur la politique (section 8.1) : `agent` peut-il faire `action` ? never | always | sometimes. */
  async verifyPolicy(action: string, opts: { agent?: string; anyRoles?: boolean } = {}): Promise<Fields> {
    const intent: Fields = { action, request_id: randomUUID().replace(/-/g, "") };
    if (opts.agent) intent.agent = opts.agent;
    if (opts.anyRoles) intent.any_roles = "true";
    const r = await this.send("policy_verify", [], intent);
    if (r.intent.purpose !== "policy_verified") throw new ControlDenied("policy_verify", r.intent.reason ?? r.intent.purpose ?? "?", r);
    // Audit 2 (2026-12-18) : une enumeration incomplete ne prouve ni never ni always.
    if (r.intent.complete !== "true" && (r.intent.verdict === "never" || r.intent.verdict === "always")) {
      return { ...r.intent, verdict: "unknown" };
    }
    return r.intent;
  }

  /**
   * Simulateur (section 8.2) : ce que changeraient ces regles CANDIDATES, sans
   * rien enregistrer. Un bloc par (agent, action) : before, after, changed,
   * max_amount_before / _after, exemples. Reserve aux auteurs de politique.
   */
  async simulatePolicy(rules: Fields[], opts: { agent?: string; anyRoles?: boolean } = {}): Promise<Fields[]> {
    const intent: Fields = { request_id: randomUUID().replace(/-/g, "") };
    if (opts.agent) intent.agent = opts.agent;
    if (opts.anyRoles) intent.any_roles = "true";
    const r = await this.send("policy_simulate", rules, intent);
    if (r.intent.purpose !== "policy_simulated") throw new ControlDenied("policy_simulate", r.intent.reason ?? r.intent.purpose ?? "?", r);
    return r.blocks.filter((b) => b.name === "SIMULATION").map((b) => b.fields);
  }

  /**
   * Rejeu d'une decision (section 8.2.1) : le maillon `seq` (ou `auditHash`)
   * d'une demande d'action, decide de nouveau avec la politique d'ALORS et
   * celle d'AUJOURD'HUI, meme demande, meme moment, memes totaux. Rien n'est
   * enregistre. Un auteur rejoue toute decision ; un agent, les siennes.
   * `verdict` : agent_misbehaved | policy_changed | ambiguous | consistent |
   * outside_policy | not_reproduced.
   */
  async replayDecision(target: { seq?: number; auditHash?: string }): Promise<DecisionReplay> {
    if ((target.seq === undefined) === (target.auditHash === undefined)) throw new Error("donner seq OU auditHash");
    const intent: Fields = { request_id: randomUUID().replace(/-/g, "") };
    if (target.seq !== undefined) {
      if (!Number.isSafeInteger(target.seq) || target.seq < 0) throw new Error("seq : entier positif");
      intent.seq = String(target.seq);
    } else intent.audit_hash = target.auditHash!;
    const r = await this.send("decision_replay", [], intent);
    if (r.intent.purpose !== "decision_replayed") throw new ControlDenied("decision_replay", r.intent.reason ?? r.intent.purpose ?? "?", r);
    const when = (w: string): Fields => {
      const f = r.blocks.find((b) => b.name === "REPLAY" && b.fields.when === w)?.fields ?? {};
      const { when: _w, ...rest } = f;
      return rest;
    };
    const i = r.intent;
    return {
      verdict: i.verdict ?? "", why: i.why ?? "", seq: i.seq ?? "", auditHash: i.audit_hash ?? "",
      agent: i.agent ?? "", action: i.action ?? "", amount: i.amount ?? "none", at: i.at ?? "",
      recorded: when("recorded"), then: when("then"), today: when("today"),
      changed: i.changed ?? "none", settingsRecorded: i.settings_recorded ?? "false",
    };
  }

  /**
   * Rejeu EN LOT (section 8.2.1) : chaque decision de `fromSeq` a `toSeq` (au
   * plus `limit`, 500 max), rejouee comme `replayDecision`. Apres un changement
   * de politique, `verdict: "policy_changed"` montre ce qu'il a touche. Un agent
   * ne rejoue que les siennes. Continuer avec `fromSeq: result.nextSeq`.
   */
  async replayDecisions(opts: { fromSeq: number; toSeq?: number; agent?: string; verdict?: string; limit?: number }): Promise<DecisionsReplayed> {
    const int = (n: number, what: string) => {
      if (!Number.isSafeInteger(n) || n < 0) throw new Error(`${what} : entier positif`);
      return String(n);
    };
    const intent: Fields = { request_id: randomUUID().replace(/-/g, ""), from_seq: int(opts.fromSeq, "fromSeq"), limit: int(opts.limit ?? 100, "limit") };
    if (opts.toSeq !== undefined) intent.to_seq = int(opts.toSeq, "toSeq");
    if (opts.agent) intent.agent = opts.agent;
    if (opts.verdict) intent.verdict = opts.verdict;
    const r = await this.send("decision_replay", [], intent);
    if (r.intent.purpose !== "decisions_replayed") throw new ControlDenied("decision_replay", r.intent.reason ?? r.intent.purpose ?? "?", r);
    const next = r.intent.next_seq;
    return {
      scanned: Number(r.intent.scanned ?? 0), shown: Number(r.intent.shown ?? 0),
      nextSeq: next === undefined || next === "none" ? null : Number(next),
      decisions: r.blocks.filter((b) => b.name === "DECISION").map(({ fields: f }) => ({
        seq: f.seq ?? "", auditHash: f.audit_hash ?? "", agent: f.agent ?? "", action: f.action ?? "", amount: f.amount ?? "none",
        at: f.at ?? "", verdict: f.verdict ?? "", why: f.why ?? "", changed: f.changed ?? "", recorded: f.recorded ?? "",
        then: f.then ?? "", today: f.today ?? "", todayReason: f.today_reason ?? "",
        ...(f.today_rule_text ? { todayRuleText: f.today_rule_text } : {}),
      })),
    };
  }

  /**
   * Recu d'execution (spec 7.11), par le systeme qui a EXECUTE l'action (une
   * gate, un proxy), signe de sa cle. `status` : ok, failed ou unknown ;
   * `result` : seule son empreinte sha256 part. Avec `serverKey`, la signature
   * du serveur sur le recu est verifiee. Leve ControlDenied si refuse.
   */
  async reportExecution(token: TokenRef, status: "ok" | "failed" | "unknown" = "ok",
                        opts: { result?: unknown; detail?: string; serverKey?: string } = {}): Promise<Fields> {
    const out = await this.control("execution_receipt", {
      audit_hash: auditHashOf(token), status, detail: opts.detail,
      result_sha256: opts.result === undefined ? undefined : resultSha256(opts.result),
    });
    if (opts.serverKey !== undefined) verifyExecutionReceipt(out, opts.serverKey);
    return out;
  }

  /**
   * Entree du grand livre (docs/GRAND_LIVRE_SPEC.md), par une source nommee
   * dans AMTHE_LEDGER_SOURCES (le relais des webhooks de la banque), jamais
   * l'agent ni l'executant. `token` : celui que le paiement portait (absent :
   * verdict `ghost`). `status` : settled, failed ou reversed. Rend le verdict
   * signe (`verdict`).
   */
  async reportLedger(ledgerRef: string, action: string, status: "settled" | "failed" | "reversed",
                     opts: { token?: TokenRef; amount?: string | number; currency?: string; payeeArg?: string; payee?: string; serverKey?: string } = {}): Promise<Fields> {
    const fields: Record<string, string | undefined> = {
      ledger_ref: ledgerRef, action, status,
      audit_hash: opts.token === undefined ? undefined : auditHashOf(opts.token),
      amount: opts.amount === undefined ? undefined : ledgerAmount(opts.amount), currency: opts.currency,
    };
    if (opts.payee !== undefined) {
      fields.payee_arg = opts.payeeArg ?? "payee";
      fields.payee_b64 = Buffer.from(String(opts.payee), "utf8").toString("base64url");
    }
    const out = await this.control("ledger_entry", fields);
    if (opts.serverKey !== undefined) verifyLedgerEntry(out, opts.serverKey);
    return out;
  }

  /**
   * Preuve exigee : une source nommee dans AMTHE_EVIDENCE_SOURCES declare une
   * preuve `kind` / `evidenceId` et ses champs. Le serveur l'exige ensuite avant
   * toute action listee dans AMTHE_EVIDENCE_REQUIRED.
   */
  async submitEvidence(kind: string, evidenceId: string, fields: Record<string, unknown>,
                       status: "valid" | "void" = "valid", reason?: string): Promise<Fields> {
    return this.control("evidence", {
      kind, evidence_id: evidenceId, status, reason, fields_b64: canonicalArgs(fields).toString("base64url"),
    });
  }

  /** Annule une preuve : plus aucun paiement ne passe avec elle. */
  async voidEvidence(kind: string, evidenceId: string, reason = "void"): Promise<Fields> {
    return this.submitEvidence(kind, evidenceId, {}, "void", reason);
  }

  /**
   * Statut d'execution signe par le serveur : pending (jeton delivre, aucun
   * recu), ok, failed ou unknown. Par jeton (ou audit_hash), ou par requestId
   * pour ses propres demandes. Avec `serverKey`, signature et nonce verifies.
   */
  async executionStatus(target: { token?: TokenRef; requestId?: string }, serverKey?: string): Promise<Fields> {
    const nonce = randomBytes(16).toString("hex");
    const intent: Fields = { nonce };
    if (target.token !== undefined) intent.audit_hash = auditHashOf(target.token);
    else if (target.requestId !== undefined) intent.request_id = target.requestId;
    else throw new Error("token ou requestId");
    const r = await this.send("execution_status", [], intent);
    if (r.intent.purpose !== "execution_status") throw new ControlDenied("execution_status", r.intent.reason ?? r.intent.purpose ?? "?", r);
    const f = r.intent;
    if (serverKey !== undefined) {
      if (f.nonce !== nonce) throw new ControlDenied("execution_status", "bad_nonce", r);
      let msg = `amthe-execution-status-v1\naudit_hash=${f.audit_hash}\nagent=${f.agent}\naction=${f.action}\nstatus=${f.status}`;
      if (f.executor !== undefined) msg += `\nexecutor=${f.executor}\nrecorded_at=${f.recorded_at}\nreceipt_hash=${f.receipt_hash}`;
      if (f.ledger !== undefined) msg += `\nledger=${f.ledger}`;
      msg += `\nnonce=${nonce}\nchecked_at=${f.checked_at}`;
      if (!verifyHex(Buffer.from(msg), f.signature ?? "", serverKey.trim())) throw new ControlDenied("execution_status", "bad_server_signature", r);
    }
    return f;
  }

  /**
   * Jeton AMTHE ET JWT d'acces OAuth (spec 7.12) pour une API qui ne sait
   * verifier qu'un JWT. Le JWT est signe par la cle du serveur (EdDSA), pour
   * `audience`, avec `authorization_details` (RFC 9396). Leve ActionDenied si refuse.
   */
  async authorizeOauth(action: string, audience: string, amount?: string | number,
                       opts: { approvalId?: string; bindKey?: boolean; args?: unknown; mandate?: string; bindPolicy?: boolean; resource?: string; requestId?: string } = {}): Promise<{ token: AuthorizationToken; accessToken: string }> {
    const { allowed, response } = await this.requestAction(action, amount, opts.approvalId, opts.bindKey ?? false, opts.args, opts.mandate,
      opts.bindPolicy ?? false, { jwt: true, audience, resource: opts.resource, requestId: opts.requestId });
    const token = allowed ? tokenFromFields(response.intent) : null;
    const jwt = response.intent.access_token;
    if (!token || !jwt) throw new ActionDenied(action, response.intent.reason ?? response.intent.purpose ?? "refuse", response.intent.rule, response.intent.rule_text);
    return { token, accessToken: jwt };
  }

  /** Mode integre : le paquet de politique SIGNE de `agent` (soi-meme par defaut), pour `LocalPolicy`. */
  async policyBundle(agent?: string): Promise<{ bundle: string; signature: string }> {
    const intent: Fields = { request_id: randomUUID().replace(/-/g, "") };
    if (agent) intent.agent = agent;
    const r = await this.send("policy_bundle", [], intent);
    if (r.intent.purpose !== "policy_bundle" || !r.intent.bundle) throw new ControlDenied("policy_bundle", r.intent.reason ?? r.intent.purpose ?? "?", r);
    return { bundle: r.intent.bundle, signature: r.intent.bundle_sig ?? "" };
  }

  /** Politique effective (section 8) : resume et regles. */
  async policy(): Promise<{ summary: Fields; rules: Fields[]; ignored: Fields[] }> {
    const r = await this.send("policy_query", [], { request_id: randomUUID().replace(/-/g, "") });
    return {
      summary: r.intent,
      rules: r.blocks.filter((b) => b.name === "POLICY_RULE").map((b) => b.fields),
      ignored: r.blocks.filter((b) => b.name === "POLICY_IGNORED").map((b) => b.fields),
    };
  }
}
