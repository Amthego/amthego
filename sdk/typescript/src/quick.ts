// Amthego en trois lignes, en TypeScript (2026-12-18) : le pendant de
// `amthego.start()` du SDK Python.
//
//   import { start } from "amthego";
//
//   const gate = await start(`
//     MAY pay_invoice <=500 total<=2000 window=86400
//     MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
//   `);
//
//   const payInvoice = gate.guard("pay_invoice",
//     async (a: { supplier_id: string; amount: number }) => { ... },   // ne s'execute qu'avec un jeton valide
//     { amountArg: "amount" });
//
//   await payInvoice({ supplier_id: "acme", amount: 450 });          // ok
//   await payInvoice({ supplier_id: "acme", amount: 600 });          // ActionDenied : au-dela de 500
//   await gate.stop();
//
// `start()` :
//   1. trouve le serveur (AMTHE_BINARY, target/ du depot, PATH, cache), ou le
//      telecharge une fois depuis la release GitHub de SERVER_VERSION, verifie
//      contre SHA256SUMS ;
//   2. le demarre en local (127.0.0.1, ports libres), base dans `./.amthego/` :
//      les totaux survivent a un redemarrage de l'application ;
//   3. cree les cles de l'auteur des regles et de l'agent ;
//   4. publie les regles, signees par l'auteur, avec recu du serveur verifie ;
//   5. rend une porte (`Gate`) : `guard` protege une fonction ; avant chaque
//      appel, un jeton signe par le serveur, lie aux arguments exacts, verifie
//      ici et consomme aupres du serveur (usage unique).
//
// Memes reglages surs que Python : une action sans regle est REFUSEE, seul
// l'auteur de `start()` fait les regles, toute erreur refuse. Meme base que
// Python pour un meme dossier `home` : les deux SDK peuvent la partager.
//
// Limite : le serveur tourne dans le meme compte que l'application. Il protege
// contre un modele manipule (injection), pas contre un code qui peut modifier
// `./.amthego/`. Pour une vraie separation : `amthe serve` sous un autre
// utilisateur, ou sur une autre machine.
import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { accessSync, chmodSync, closeSync, constants, existsSync, mkdirSync, mkdtempSync, openSync, readFileSync, renameSync, rmSync,
         statSync, writeFileSync } from "node:fs";
import { createServer, connect } from "node:net";
import { homedir, tmpdir } from "node:os";
import { dirname, join, resolve, delimiter } from "node:path";
import { fileURLToPath } from "node:url";
import { gunzipSync, inflateRawSync } from "node:zlib";
import { AmtheAgent, ActionDenied, PolicyNotConfirmed, shownRule } from "./agent.js";
import { AmtheGuard, Unauthorized } from "./guard.js";
import { decode as decodeCompact, MODALITIES, CompactError } from "./compact.js";
import { conditions } from "./local.js";
import type { Fields } from "./wire.js";

/** Version du serveur telecharge : celle de la release GitHub avec laquelle ce
 *  SDK a ete teste (AMTHE_SERVER_VERSION pour une autre). A monter a chaque release. */
/** Creates the file only if it is not there ("wx"): a file made by another
 *  process in the meantime is kept (CodeQL js/file-system-race). */
function writeOnce(file: string, text: string): void {
  try {
    writeFileSync(file, text, { flag: "wx" });
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code !== "EEXIST") throw e;
  }
}

export const SERVER_VERSION = "0.2.18";
export const REPO = "Amthego/amthego";
const OWNER = "amthego_owner";
const EXE = process.platform === "win32" ? "amthe_parser.exe" : "amthe_parser";
const MAX_ARCHIVE = 200 * 1024 * 1024;

export class BinaryError extends Error {}
export class RulesChanged extends Error {}

// -- Le serveur : trouve, ou telecharge ------------------------------------------

/** Nom de l'archive publiee pour ce systeme, ou null. */
export function platformTag(platform: string = process.platform, arch: string = process.arch): [string, string] | null {
  const tags: Record<string, [string, string]> = {
    "linux/x64": ["linux-x86_64", "tar.gz"], "linux/arm64": ["linux-arm64", "tar.gz"],
    "darwin/arm64": ["macos-arm64", "tar.gz"], "darwin/x64": ["macos-x86_64", "tar.gz"],
    "win32/x64": ["windows-x86_64", "zip"],
  };
  return tags[`${platform}/${arch}`] ?? null;
}

export function serverVersion(): string {
  return (process.env.AMTHE_SERVER_VERSION ?? "").trim().replace(/^v/, "") || SERVER_VERSION;
}

export function cacheDir(version: string = serverVersion()): string {
  return join(process.env.AMTHEGO_HOME || join(homedir(), ".amthego"), "bin", version);
}

function usable(p: string | undefined | null): p is string {
  if (!p) return false;
  try { accessSync(p, constants.X_OK); return statSync(p).isFile(); } catch { return false; }
}

/** Un serveur deja present, ou null : `explicit`, AMTHE_BINARY, target/ du depot
 *  (developpement), PATH, puis le cache ~/.amthego/bin/<version>/. */
export function findLocal(explicit?: string): string | null {
  const here = dirname(fileURLToPath(import.meta.url));
  const cands: (string | undefined)[] = [explicit, process.env.AMTHE_BINARY];
  // dist/src -> sdk/typescript -> depot ; et le dossier courant.
  for (const repo of [resolve(here, "..", "..", "..", ".."), process.cwd()]) {
    cands.push(join(repo, "target", "release", EXE), join(repo, "target", "debug", EXE));
  }
  for (const dir of (process.env.PATH ?? "").split(delimiter)) if (dir) cands.push(join(dir, EXE));
  cands.push(join(cacheDir(), EXE));
  for (const c of cands) if (usable(c)) return resolve(c!);
  return null;
}

async function fetchLimited(url: string, limit = MAX_ARCHIVE): Promise<Buffer> {
  let r: globalThis.Response;
  try {
    r = await fetch(url, { headers: { "User-Agent": "amthego-installer" }, redirect: "follow" });
  } catch (e) {
    throw new BinaryError(`${url}: ${(e as Error).message}`);
  }
  if (r.status === 404) throw new BinaryError(`${url} not found (release not yet published for this version?)`);
  if (!r.ok) throw new BinaryError(`${url}: HTTP ${r.status}`);
  const data = Buffer.from(await r.arrayBuffer());
  if (data.length > limit) throw new BinaryError(`${url}: archive too large`);
  return data;
}

// Signature Sigstore de SHA256SUMS (2026-12-22), comme amthe_bin.py : publiee
// a partir de 0.2.18 par .github/workflows/release.yml (cosign sans cle).
// L'identite est epinglee : CE workflow, de CE depot, pour CE tag.
export const SIGNED_FROM = [0, 2, 18];
export const OIDC_ISSUER = "https://token.actions.githubusercontent.com";

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** L'identite du certificat attendue pour `version` (regexp cosign). */
export function sigstoreIdentity(version: string): string {
  return `^https://github\\.com/${escapeRe(REPO)}/\\.github/workflows/release\\.yml@refs/tags/v${escapeRe(version)}$`;
}

function whichCosign(): string | null {
  for (const dir of (process.env.PATH ?? "").split(delimiter)) {
    if (dir && usable(join(dir, process.platform === "win32" ? "cosign.exe" : "cosign"))) return join(dir, process.platform === "win32" ? "cosign.exe" : "cosign");
  }
  return null;
}

/**
 * Verifie la signature Sigstore de SHA256SUMS avec cosign, s'il est la.
 * AMTHE_SIGSTORE : `auto` (defaut) verifie si cosign est installe, previent
 * sinon ; `require` refuse sans cosign ou sans signature ; `off` ne verifie pas.
 * A partir de 0.2.18, une version sans signature est refusee (sauf `off`).
 */
export async function checkSigstore(sums: Buffer, baseUrl: string, version: string,
                                    opts: { quiet?: boolean; fetch?: (url: string) => Promise<Buffer>; cosign?: string | null } = {}): Promise<void> {
  const mode = (process.env.AMTHE_SIGSTORE ?? "auto").trim().toLowerCase() || "auto";
  if (!["auto", "require", "off"].includes(mode)) throw new BinaryError(`AMTHE_SIGSTORE=${mode}: auto, require or off`);
  if (mode === "off") return;
  const v = version.split("-")[0].split(".").map((x) => Number(x));
  let signed = false;
  for (let i = 0; i < 3; i++) {
    const a = v[i] ?? 0, b = SIGNED_FROM[i];
    if (Number.isNaN(a)) break;
    if (a !== b) { signed = a > b; break; }
    if (i === 2) signed = true;
  }
  let bundle: Buffer;
  try {
    bundle = await (opts.fetch ?? ((u: string) => fetchLimited(u, 1024 * 1024)))(`${baseUrl}/SHA256SUMS.sigstore.json`);
  } catch (e) {
    if (signed || mode === "require") throw new BinaryError(`no Sigstore signature for SHA256SUMS (${(e as Error).message}); set AMTHE_SIGSTORE=off to skip it`);
    return;
  }
  const cosign = opts.cosign === undefined ? whichCosign() : opts.cosign;
  if (!cosign) {
    if (mode === "require") throw new BinaryError("cosign not found: cannot check the Sigstore signature (AMTHE_SIGSTORE=require)");
    if (!opts.quiet) {
      process.stderr.write("amthego: cosign not found, the Sigstore signature of SHA256SUMS is not checked (SHA256SUMS only). " +
        "Install cosign, or set AMTHE_SIGSTORE=require to refuse.\n");
    }
    return;
  }
  const dir = mkdtempSync(join(tmpdir(), "amthe_sigstore_"));
  try {
    writeFileSync(join(dir, "SHA256SUMS"), sums);
    writeFileSync(join(dir, "bundle.json"), bundle);
    const r = spawnSync(cosign, ["verify-blob", join(dir, "SHA256SUMS"), "--bundle", join(dir, "bundle.json"),
      "--certificate-identity-regexp", sigstoreIdentity(version), "--certificate-oidc-issuer", OIDC_ISSUER],
    { encoding: "utf8", timeout: 120_000 });
    if (r.error) throw new BinaryError(`cosign failed: ${r.error.message}`);
    if (r.status !== 0) throw new BinaryError("Sigstore signature of SHA256SUMS refused: " + (r.stderr || r.stdout || "").trim().slice(-500));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

export function expectedSha(sums: Buffer, name: string): string {
  for (const line of sums.toString("utf8").split("\n")) {
    const parts = line.trim().split(/\s+/);
    if (parts.length === 2 && parts[1].replace(/^\*/, "") === name) return parts[0].toLowerCase();
  }
  throw new BinaryError(`${name} missing from SHA256SUMS`);
}

const base = (p: string) => p.split("/").pop() ?? "";

/** Le contenu du binaire, et rien d'autre : aucun chemin de l'archive n'est ecrit. */
export function extractBinary(archive: Buffer, ext: string, exe: string = EXE): Buffer {
  if (ext === "zip") {
    // Repertoire central (fin de l'archive), puis l'en-tete local de l'entree.
    let eocd = -1;
    for (let i = archive.length - 22; i >= Math.max(0, archive.length - 65557); i--) {
      if (archive.readUInt32LE(i) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new BinaryError("bad zip archive");
    const count = archive.readUInt16LE(eocd + 10);
    let p = archive.readUInt32LE(eocd + 16);
    for (let n = 0; n < count; n++) {
      if (archive.readUInt32LE(p) !== 0x02014b50) throw new BinaryError("bad zip archive");
      const method = archive.readUInt16LE(p + 10), csize = archive.readUInt32LE(p + 20), usize = archive.readUInt32LE(p + 24);
      const nlen = archive.readUInt16LE(p + 28), xlen = archive.readUInt16LE(p + 30), clen = archive.readUInt16LE(p + 32);
      const local = archive.readUInt32LE(p + 42);
      const name = archive.subarray(p + 46, p + 46 + nlen).toString("utf8");
      p += 46 + nlen + xlen + clen;
      if (name.endsWith("/") || base(name) !== exe) continue;
      if (archive.readUInt32LE(local) !== 0x04034b50) throw new BinaryError("bad zip archive");
      const start = local + 30 + archive.readUInt16LE(local + 26) + archive.readUInt16LE(local + 28);
      const data = archive.subarray(start, start + csize);
      const out = method === 0 ? Buffer.from(data) : method === 8 ? inflateRawSync(data, { maxOutputLength: MAX_ARCHIVE }) : null;
      if (!out) throw new BinaryError(`unsupported zip method ${method}`);
      if (out.length !== usize) throw new BinaryError("bad zip archive");
      return out;
    }
  } else {
    const tar = gunzipSync(archive, { maxOutputLength: MAX_ARCHIVE });
    let p = 0;
    let longName: string | null = null;
    while (p + 512 <= tar.length) {
      const h = tar.subarray(p, p + 512);
      if (h.every((b) => b === 0)) break;
      const str = (a: number, b: number) => h.subarray(a, b).toString("utf8").replace(/\0.*$/s, "");
      let name = str(0, 100);
      const prefix = str(345, 500);
      if (prefix) name = `${prefix}/${name}`;
      const size = parseInt(str(124, 136).trim() || "0", 8);
      const type = String.fromCharCode(h[156] || 48);
      if (!Number.isFinite(size) || size < 0) throw new BinaryError("bad tar archive");
      const body = tar.subarray(p + 512, p + 512 + size);
      p += 512 + Math.ceil(size / 512) * 512;
      if (type === "L") { longName = body.toString("utf8").replace(/\0.*$/s, ""); continue; }
      if (type === "x" || type === "g") continue;       // en-tetes pax
      if (longName !== null) { name = longName; longName = null; }
      if ((type === "0" || type === "\0") && base(name) === exe) return Buffer.from(body);
    }
  }
  throw new BinaryError(`${exe} missing from the archive`);
}

/** Telecharge, verifie et installe le serveur dans le cache. Rend son chemin. */
export async function downloadServer(version: string = serverVersion(), quiet = false): Promise<string> {
  if (["1", "true", "yes"].includes((process.env.AMTHE_NO_DOWNLOAD ?? "").trim())) {
    throw new BinaryError("download disabled (AMTHE_NO_DOWNLOAD)");
  }
  const tag = platformTag();
  if (!tag) throw new BinaryError(`no published server for ${process.platform} ${process.arch}`);
  const [suffix, ext] = tag;
  const name = `amthe_parser-${version}-${suffix}.${ext}`;
  const url = `https://github.com/${REPO}/releases/download/v${version}`;
  if (!quiet) process.stderr.write(`amthego: downloading the server ${version} (${suffix}), once...\n`);
  const sums = await fetchLimited(`${url}/SHA256SUMS`, 1024 * 1024);
  await checkSigstore(sums, url, version, { quiet });
  const want = expectedSha(sums, name);
  const archive = await fetchLimited(`${url}/${name}`);
  const got = createHash("sha256").update(archive).digest("hex");
  if (got !== want) throw new BinaryError(`${name}: checksum ${got} differs from SHA256SUMS (${want})`);
  const binary = extractBinary(archive, ext);
  const dir = cacheDir(version);
  mkdirSync(dir, { recursive: true });
  const tmp = join(dir, `.amthe_parser.${process.pid}.${Date.now()}`);
  try {
    writeFileSync(tmp, binary, { mode: 0o755 });
    chmodSync(tmp, 0o755);
    renameSync(tmp, join(dir, EXE));           // atomique : deux processus a la fois ne se genent pas
  } catch (e) {
    rmSync(tmp, { force: true });
    throw e;
  }
  if (!quiet) process.stderr.write(`amthego: server installed in ${join(dir, EXE)}\n`);
  return join(dir, EXE);
}

/** Chemin du serveur : present, sinon telecharge. BinaryError sinon. */
export async function serverBinary(explicit?: string, quiet = false): Promise<string> {
  // Un chemin donne est le seul essaye : jamais un autre serveur a sa place.
  if (explicit) {
    if (usable(explicit)) return resolve(explicit);
    throw new BinaryError(`${explicit}: not found or not executable`);
  }
  const found = findLocal();
  if (found) return found;
  try {
    return await downloadServer(serverVersion(), quiet);
  } catch (e) {
    throw new BinaryError(`AMTHE server not found, and ${(e as Error).message}. Build it: cargo build --release `
      + "--bin amthe_parser (in the repository), then AMTHE_BINARY=<path>.");
  }
}

// -- Les regles ---------------------------------------------------------------------

/** Les regles en relations AMTHE. Une ligne qui commence par la modalite vise
 *  l'agent de la porte ; `#` commente. Une liste de relations est aussi acceptee. */
export function relations(rules: string | Record<string, unknown>[] | null | undefined, agent: string): Fields[] {
  if (rules === null || rules === undefined) return [];
  if (Array.isArray(rules)) {
    return rules.map((r) => {
      if (r === null || typeof r !== "object" || Array.isArray(r)) throw new Error("rules: a text, or a list of relations (objects)");
      return Object.fromEntries(Object.entries(r).map(([k, v]) => [k, String(v)]));
    });
  }
  const lines: { n: number; shown: string; line: string }[] = [];
  String(rules).split(/\r?\n/).forEach((raw, i) => {
    const line = raw.trim();
    if (!line || line.startsWith("#")) return;
    lines.push({ n: i + 1, shown: line, line: MODALITIES.includes(line.split(/\s+/)[0]) ? `${agent} ${line}` : line });
  });
  if (!lines.length) return [];
  try {
    return decodeCompact(lines.map((l) => l.line).join("\n"));
  } catch (e) {
    if (!(e instanceof CompactError)) throw e;
    // Dire QUELLE ligne de l'utilisateur, en anglais, avec la forme attendue
    // (le detail du module compact reste tel quel). Meme texte que Python.
    for (const l of lines) {
      try {
        decodeCompact(l.line);
      } catch (one) {
        if (!(one instanceof CompactError)) throw one;
        throw new CompactError(`rule on line ${l.n} cannot be read: '${l.shown}' (${detail(one)}). ${RULE_FORM}`);
      }
    }
    throw new CompactError(`rules cannot be read (${detail(e)}). ${RULE_FORM}`);
  }
}

const RULE_FORM = "A rule is [agent] MAY|MUST_NOT <action> followed by conditions such as <=500, >100, "
  + "total<=2000 window=86400, total_per=<argument>, count_at_most=20 count_window_secs=3600 "
  + "(docs/PLAFONDS_CUMULES_SPEC.md).";

function detail(e: Error): string {
  return e.message.replace(/^line \d+: /, "");
}

/** Empreinte des regles, la meme que le SDK Python (json.dumps trie, compact). */
export function fingerprint(rels: Fields[]): string {
  const canon = (v: unknown): string => {
    if (Array.isArray(v)) return `[${v.map(canon).join(",")}]`;
    if (v !== null && typeof v === "object") {
      return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canon((v as Record<string, unknown>)[k])}`).join(",")}}`;
    }
    return JSON.stringify(v);
  };
  return createHash("sha256").update(canon(rels), "utf8").digest("hex");
}

/** Actions qu'une permission ouvre avec un plafond PAR APPEL, sans plafond
 *  cumule ni quota : 200 appels sous le plafond passeraient tous. */
export function splitRisks(rels: Fields[]): string[] {
  const capped = new Set<string>(), perCall = new Set<string>();
  for (const r of rels) {
    if (!r.modality || !r.object) continue;
    const attrs: Record<string, string> = {};
    for (const [k, v] of Object.entries(r)) if (!["type", "subject", "object", "modality"].includes(k)) attrs[k] = v;
    const c = conditions(attrs);
    if (["total_above", "total_at_most", "count_above", "count_at_most"].some((k) => c[k] !== null)) capped.add(r.object);
    else if (r.modality === "MAY" && c.amount_at_most !== null) perCall.add(r.object);
  }
  return [...perCall].filter((a) => !capped.has(a)).sort().map((a) =>
    `${a}: a per-call cap with no cumulative cap or quota; repeated calls under the cap all pass `
    + "(add for example total_at_most=... total_window_secs=86400, or use limits(..., { perDay: ... }))");
}

function num(x: unknown, name: string): string {
  if (typeof x !== "number" || !Number.isFinite(x) || x <= 0) throw new Error(`${name}: a positive number is required, got ${String(x)}`);
  return String(x);
}

export interface LimitsOptions {
  /** Le plus qu'un appel peut deplacer. */
  perCall: number;
  /** Le plus que cet agent peut deplacer sur `window` secondes. */
  perDay?: number;
  /** Le plus qu'un beneficiaire peut recevoir sur `window`, tous agents (avec `payeeArg`). */
  perPayeePerDay?: number;
  /** L'argument qui nomme le beneficiaire. */
  payeeArg?: string;
  /** Le plus d'appels de cet agent en une heure. */
  callsPerHour?: number;
  /** Un budget sur `window` pour tous les agents ensemble. */
  allAgentsPerDay?: number;
  agent?: string;
  window?: number;
}

/** Plafonds prets a l'emploi pour une action, en texte de regles pour `start()`.
 *
 *    const rules = limits("pay_invoice", { perCall: 500, perDay: 2000, perPayeePerDay: 1000, payeeArg: "supplier_id" });
 *    const gate = await start(rules);
 *
 *  Le meme texte que `amthego.limits()` en Python. Plusieurs actions : joindre par "\n". */
export function limits(action: string, o: LimitsOptions): string {
  if (typeof action !== "string" || !action.trim() || /\s/.test(action)) throw new Error(`action: one word, got ${JSON.stringify(action)}`);
  if ((o.perPayeePerDay === undefined) !== (o.payeeArg === undefined)) throw new Error("perPayeePerDay and payeeArg go together");
  if (o.payeeArg !== undefined && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(o.payeeArg)) throw new Error(`payeeArg: an argument name, got ${JSON.stringify(o.payeeArg)}`);
  const window = o.window ?? 86400;
  if (!Number.isInteger(window) || window <= 0) throw new Error(`window: a positive number of seconds, got ${window}`);
  const lead = o.agent ? `${o.agent} ` : "";
  const may = [`${lead}MAY ${action}`, "<=" + num(o.perCall, "perCall")];
  if (o.perDay !== undefined) may.push("total<=" + num(o.perDay, "perDay"), `window=${window}`);
  if (o.callsPerHour !== undefined) {
    if (!Number.isInteger(o.callsPerHour) || o.callsPerHour <= 0) throw new Error(`callsPerHour: a positive whole number, got ${o.callsPerHour}`);
    may.push(`count_at_most=${o.callsPerHour}`, "count_window_secs=3600");
  }
  const lines = [may.join(" ")];
  if (o.perPayeePerDay !== undefined) {
    lines.push(`${lead}MUST_NOT ${action} total>${num(o.perPayeePerDay, "perPayeePerDay")} window=${window} total_per=${o.payeeArg}`);
  }
  if (o.allAgentsPerDay !== undefined) {
    lines.push(`${lead}MUST_NOT ${action} total>${num(o.allAgentsPerDay, "allAgentsPerDay")} window=${window} total_scope=all`);
  }
  return lines.join("\n");
}

// -- La porte -------------------------------------------------------------------------

function freePort(): Promise<number> {
  return new Promise((res, rej) => {
    const s = createServer();
    s.on("error", rej);
    s.listen(0, "127.0.0.1", () => { const p = (s.address() as { port: number }).port; s.close(() => res(p)); });
  });
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const isOpen = (port: number) => new Promise<boolean>((res) => {
  const s = connect({ port, host: "127.0.0.1" }, () => { s.end(); res(true); });
  s.on("error", () => res(false));
});

export interface StartOptions {
  /** Nom de l'agent qui demande les autorisations (defaut "agent"). */
  agent?: string;
  /** Dossier de la base et des journaux (defaut ./.amthego). */
  home?: string;
  /** Repartir d'une base vide (les totaux aussi). */
  reset?: boolean;
  /** Chemin du serveur (sinon trouve ou telecharge). */
  binary?: string;
  /** Avertissements (plafond par appel sans plafond cumule) ; console.warn par defaut. */
  onWarning?: (message: string) => void;
}

export interface GuardOpts {
  /** L'argument qui porte le montant (compte par les plafonds). */
  amountArg?: string;
  /** "raise" (defaut) : ActionDenied ; "message" : rend le texte du refus. */
  onDeny?: "raise" | "message";
}

/** Le refus tel que le lit un modele, identique dans tous les SDK. */
export function refusalMessage(e: ActionDenied): string {
  return `Refused by Amthego: action ${JSON.stringify(e.action)}, reason ${e.reason}` + shownRule(e.rule, e.ruleText);
}

/** Un serveur AMTHE local et l'agent qui lui demande ses autorisations. */
export class Gate {
  readonly serverKey: string;
  /** Auteur des regles de ce projet (`amthego_owner_<id>`, data/owner.id). */
  owner = "";
  private readonly guardian: AmtheGuard;
  private readonly agentClient: AmtheAgent;

  private constructor(readonly home: string, readonly agent: string, readonly port: number,
                      private readonly proc: ChildProcess, serverKey: string) {
    this.serverKey = serverKey;
    this.agentClient = new AmtheAgent(agent, { host: "127.0.0.1", port });
    // Le jeton est demande et verifie dans CE processus : la preuve de
    // possession n'apporte rien ici. Il est consomme aupres du serveur (online).
    this.guardian = new AmtheGuard(serverKey, { requireProof: false, requireArgs: false, online: { host: "127.0.0.1", port } });
  }

  /** @internal Voir `start()`. */
  static async open(home: string, agent: string, binary: string, rels: Fields[], reset: boolean,
                    onWarning: (m: string) => void): Promise<Gate> {
    const root = resolve(home);
    const data = join(root, "data");
    const stamp = join(root, "rules.sha256");
    const want = fingerprint(rels);
    if (reset && existsSync(root)) {
      rmSync(data, { recursive: true, force: true });
      rmSync(stamp, { force: true });
    }
    const have = existsSync(stamp) ? readFileSync(stamp, "utf8").trim() : null;
    if (have !== null && have !== want) {
      throw new RulesChanged(`the rules differ from those already in ${data}: the old rules would stay in force next to `
        + "the new ones. start(..., { reset: true }) starts from an empty database (totals included).");
    }
    mkdirSync(data, { recursive: true });
    // Auteur des regles PROPRE A CE PROJET (L1, red-team 2026-12-18), memes
    // fichiers que amthego.start() en Python : data/owner.id et data/owner.key.
    // Un projet cree avant : ses regles sont republiees sous ce nouvel auteur.
    const idFile = join(data, "owner.id");
    const migrate = have !== null && !existsSync(idFile);
    if (!existsSync(idFile)) writeOnce(idFile, randomBytes(8).toString("hex") + "\n");
    const ownerName = `${OWNER}_${readFileSync(idFile, "utf8").trim()}`;
    // La base contient la cle PRIVEE du serveur : jamais dans git.
    const ignore = join(root, ".gitignore");
    if (!existsSync(ignore)) writeOnce(ignore, "# cree par amthego : cle privee du serveur et base, a ne pas versionner\n*\n");
    const port = await freePort(), restPort = await freePort();
    const env: NodeJS.ProcessEnv = {};
    for (const [k, v] of Object.entries(process.env)) if (!k.startsWith("AMTHE_")) env[k] = v;
    Object.assign(env, {
      AMTHE_PORT: String(port), AMTHE_REST_PORT: String(restPort), AMTHE_BIND_HOST: "127.0.0.1",
      AMTHE_POLICY_AUTHORS: ownerName,    // seul l'auteur de CE projet fait les regles
      AMTHE_ACTION_DEFAULT: "deny",       // une action sans regle est refusee
      AMTHE_KB_VERIFY: "off",
    });
    const log = openSync(join(root, "server.log"), "a");
    const proc = spawn(binary, [], { cwd: data, env, stdio: ["ignore", log, log] });
    closeSync(log);
    let exited: number | null | undefined;
    proc.on("exit", (code) => { exited = code; });
    let spawnError: Error | undefined;
    proc.on("error", (e) => { spawnError = e; });
    // Le serveur ne garde pas Node en vie, et s'arrete avec lui.
    proc.unref();
    const kill = () => { if (proc.exitCode === null) proc.kill(); };
    process.once("exit", kill);
    const fail = (msg: string) => { kill(); process.removeListener("exit", kill); return new Error(msg); };
    let up = false;
    for (let i = 0; i < 240 && !up; i++) {
      if (spawnError) throw fail(`the AMTHE server could not start: ${spawnError.message}`);
      if (exited !== undefined) throw fail(`the AMTHE server stopped (code ${exited}); see ${join(root, "server.log")}`);
      up = await isOpen(port);
      if (!up) await sleep(250);
    }
    if (!up) throw fail(`the AMTHE server does not answer; see ${join(root, "server.log")}`);
    try {
      const serverKey = readFileSync(join(data, "amthe_adn.db.server_key.pub"), "utf8").trim();
      if (have === null || migrate) {
        if (rels.length) {
          for (const w of splitRisks(rels)) onWarning("amthego: " + w);
          const owner = new AmtheAgent(ownerName, { host: "127.0.0.1", port, keyFile: join(data, "owner.key") });
          if (!(await owner.register())) throw new Error("the rules author could not register with the server");
          try {
            await owner.publishPolicy(rels, serverKey);
          } catch (e) {
            if (!(e instanceof PolicyNotConfirmed)) throw e;
            // La raison precise est dans le journal du serveur : la remonter.
            const why = readFileSync(join(root, "server.log"), "utf8").split("\n").filter((l) => l.includes("Policy rejected"))
              .map((l) => l.replace(/^.*Policy rejected for '[^']*': /, "").trim());
            throw new Error("rules refused by the server: " + (why.length ? why[why.length - 1] : `see ${join(root, "server.log")}`));
          }
        }
        writeFileSync(stamp, want + "\n");
      }
      const gate = new Gate(root, agent, port, proc, serverKey);
      gate.owner = ownerName;
      gate.unhook = () => process.removeListener("exit", kill);
      return gate;
    } catch (e) {
      throw fail((e as Error).message);
    }
  }

  private unhook: () => void = () => {};

  /** Jeton signe pour une action, sans protection de fonction (ou ActionDenied). */
  async authorize(action: string, amount?: string | number, args?: Record<string, unknown>) {
    try {
      await this.agentClient.register();
      return await this.agentClient.authorize(action, amount, args === undefined ? {} : { args });
    } catch (e) {
      if (e instanceof ActionDenied) throw e;
      throw new ActionDenied(action, `amthe_indisponible:${(e as Error).name}`);
    }
  }

  /** Protege `fn` : elle ne s'execute qu'avec un jeton AMTHE valide pour CET
   *  appel, lie a ses arguments exacts et consomme une seule fois. `fn` recoit
   *  un objet d'arguments (en JSON : ce que le jeton fixe). Refus : ActionDenied
   *  (raison dans `.reason`), ou le texte avec `onDeny: "message"`. */
  guard<A extends Record<string, unknown>, R>(action: string, fn: (args: A) => R | Promise<R>,
                                              opts: GuardOpts = {}): (args: A) => Promise<R | string> {
    if (!/^\S+$/.test(action)) throw new Error(`action: one word, got ${JSON.stringify(action)}`);
    const onDeny = opts.onDeny ?? "raise";
    if (onDeny !== "raise" && onDeny !== "message") throw new Error('onDeny is "raise" or "message"');
    const refuse = (e: ActionDenied) => {
      if (onDeny === "raise") throw e;
      return refusalMessage(e);
    };
    const wrapped = async (args: A): Promise<R | string> => {
      let bound: Record<string, unknown>;
      try {
        bound = await this.check(action, args, opts.amountArg);
      } catch (e) {
        return refuse(e as ActionDenied);
      }
      // Les arguments que le jeton fixe : la copie JSON verifiee, pas l'objet d'origine.
      return await fn(bound as A);
    };
    return wrapped;
  }

  /**
   * Verifie un appel SANS executer de fonction : jeton pour `action` et ces
   * arguments exacts, verifie et consomme (usage unique). Rend la copie JSON
   * des arguments que le jeton fixe (a passer a la fonction). Leve
   * ActionDenied (serveur injoignable : `amthe_indisponible:...`, jeton
   * invalide : `jeton_invalide:...`). Utilise par les gardes d'outils
   * (frameworks.ts).
   */
  async check(action: string, args: unknown, amountArg?: string): Promise<Record<string, unknown>> {
    try {
      if (args === null || typeof args !== "object" || Array.isArray(args)) throw new ActionDenied(action, "bad_args");
      const bound = JSON.parse(JSON.stringify(args)) as Record<string, unknown>;
      let amount: string | undefined;
      if (amountArg !== undefined) {
        const v = bound[amountArg];
        if (v === undefined || v === null || typeof v === "boolean" || typeof v === "object") throw new ActionDenied(action, "missing_amount");
        amount = String(v);
      }
      const token = await this.authorize(action, amount, bound);
      try {
        await this.guardian.run(token, action, () => undefined, { agent: this.agent, amount, args: bound });
      } catch (e) {
        if (e instanceof Unauthorized) throw new ActionDenied(action, `jeton_invalide:${e.reason}`);
        throw e;
      }
      return bound;
    } catch (e) {
      if (e instanceof ActionDenied) throw e;
      throw new ActionDenied(action, `amthe_indisponible:${(e as Error).name}`);
    }
  }

  /** Arrete le serveur (aussi fait a la sortie du programme). */
  async stop(): Promise<void> {
    this.unhook();
    if (this.proc.exitCode !== null || this.proc.signalCode !== null) return;
    const done = new Promise<void>((r) => this.proc.once("exit", () => r()));
    this.proc.kill();
    const t = setTimeout(() => { if (this.proc.exitCode === null) this.proc.kill("SIGKILL"); }, 15000);
    await done;
    clearTimeout(t);
  }

  async [Symbol.asyncDispose](): Promise<void> {
    await this.stop();
  }
}

/** Demarre un serveur AMTHE local avec ces regles et rend la porte (`Gate`). */
export async function start(rules?: string | Record<string, unknown>[] | null, opts: StartOptions = {}): Promise<Gate> {
  const agent = opts.agent ?? "agent";
  const binary = await serverBinary(opts.binary);
  return Gate.open(opts.home ?? ".amthego", agent, binary, relations(rules, agent), opts.reset ?? false,
                   opts.onWarning ?? ((m) => console.warn(m)));
}
