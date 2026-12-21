// Formes AMTHE specialisees (2026-12-21) : portage exact de
// sdk/python/amthe_formes.py. Meme texte, meme lecture : verifie par les
// vecteurs test/formes_vectors.json, produits par le SDK Python
// (scripts/make_formes_vectors.py).
//
//   serie         series temporelles : debut, pas, puis seulement les valeurs
//   graphe        noeuds en table, aretes « a>b »
//   conversation  messages {role, content} : « #role » puis le texte brut
//   appels        appels d'outils {name, arguments} : syntaxe d'appel
//   matrice       vecteurs et matrices de nombres
//   mixte         structure d'objets, listes d'objets en tables a cellules JSON
//   changements   operations JSON Patch (RFC 6902) ; diff et apply
//   relationnel   donnees irregulieres : chemins condenses, tables strictes, « ? »
//
// Limites, connues et sans perte de valeur (les memes que l'arbre indente) :
// - un nombre est ecrit comme JavaScript l'ecrit (1.0 donne « 1 », 1e16
//   donne « 10000000000000000 ») ;
// - un objet dont une cle ressemble a un entier garde l'ordre de JavaScript ;
// - JavaScript ne distingue pas 1 de 1.0 : diff ne voit pas de changement la
//   ou Python en voit un, et une serie a temps 60.0 est une serie entiere ;
// - le format de date d'une serie relue ne connait que %Y %m %d %H %M %S %%.
import type { Json } from "./tree.js";
import { CompactError } from "./compact.js";
import { put } from "./own.js";
import { cell, cellIn, iname, named, rawTokens, TreeIndentedError } from "./tree_indented.js";

type Obj = { [k: string]: Json };

// Espaces de Python (str.isspace), pour strip, split et les \s des expressions.
export const WS = "\\t\\n\\x0b\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
const S = `[^${WS}]`;
const SP = `[${WS}]`;
// « $ » de Python accepte aussi un « \n » final.
const NAME = /^[A-Za-z_][A-Za-z0-9_.]*\n?$/;

const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const has = (o: object, k: string): boolean => Object.prototype.hasOwnProperty.call(o, k);
const err = (m: string) => new CompactError(m);

export function pyStrip(s: string): string {
  return s.replace(new RegExp(`^${SP}+|${SP}+$`, "g"), "");
}

function pySplit(s: string): string[] {
  return s.split(new RegExp(`${SP}+`)).filter((x) => x !== "");
}

function lstripSpaces(s: string): number {
  let i = 0;
  while (i < s.length && s[i] === " ") i += 1;
  return i;
}

/** Verite de Python : 0, "", [], {} et null sont faux. */
function pyTruthy(v: Json): boolean {
  if (Array.isArray(v)) return v.length > 0;
  if (isObj(v)) return Object.keys(v).length > 0;
  return !!v;
}

/** int() de Python sur un texte : espaces, signe, chiffres, « _ » entre chiffres. */
function pyInt(s: Json): number {
  if (typeof s === "number" && Number.isInteger(s)) return s;
  if (typeof s !== "string") throw err(`entier attendu : ${JSON.stringify(s)}`);
  const t = pyStrip(s);
  if (!/^[+-]?\d+(?:_\d+)*$/.test(t)) throw err(`entier attendu : ${JSON.stringify(s)}`);
  return Number(t.replace(/_/g, ""));
}

// ------------------------------------------------------------ JSON de Python

/** json.dumps(v, ensure_ascii=False, separators=(",", ":")). */
export function J(v: Json | undefined): string {
  if (v === undefined) throw err("valeur absente");
  if (typeof v === "number") {
    if (!Number.isFinite(v)) throw err(`nombre non representable en JSON : ${v}`);
    return String(v);
  }
  if (Array.isArray(v)) return "[" + v.map(J).join(",") + "]";
  if (isObj(v)) return "{" + Object.entries(v).map(([k, x]) => JSON.stringify(k) + ":" + J(x)).join(",") + "}";
  return JSON.stringify(v);
}

const JWS = " \t\n\r";
const NUMBER = /-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?/y;

function skipWs(s: string, i: number): number {
  while (i < s.length && JWS.includes(s[i])) i += 1;
  return i;
}

function jsonError(s: string, i: number, what = "valeur JSON attendue"): CompactError {
  return err(`${what} : ${JSON.stringify(s.slice(i, i + 40))}`);
}

function scanString(s: string, i: number): [string, number] {
  // i : juste apres le « " » ouvrant
  let out = "";
  for (;;) {
    let j = i;
    while (j < s.length && s[j] !== '"' && s[j] !== "\\" && s.charCodeAt(j) >= 0x20) j += 1;
    out += s.slice(i, j);
    if (j >= s.length) throw jsonError(s, i, "chaine JSON non terminee");
    const ch = s[j];
    if (ch === '"') return [out, j + 1];
    if (ch !== "\\") throw jsonError(s, j, "caractere de controle dans une chaine JSON");
    const e = s[j + 1];
    const simple: Record<string, string> = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };
    if (e !== undefined && has(simple, e)) {
      out += simple[e];
      i = j + 2;
    } else if (e === "u") {
      const hex = s.slice(j + 2, j + 6);
      if (!/^[0-9a-fA-F]{4}$/.test(hex)) throw jsonError(s, j, "echappement \\u invalide");
      out += String.fromCharCode(parseInt(hex, 16));
      i = j + 6;
    } else {
      throw jsonError(s, j, "echappement invalide");
    }
  }
}

function scanOnce(s: string, i: number): [Json, number] {
  if (i >= s.length) throw jsonError(s, i);
  const ch = s[i];
  if (ch === '"') return scanString(s, i + 1);
  if (ch === "{") {
    const obj: Obj = {};
    i = skipWs(s, i + 1);
    if (s[i] === "}") return [obj, i + 1];
    for (;;) {
      if (s[i] !== '"') throw jsonError(s, i, "nom de champ JSON attendu");
      let key: string;
      [key, i] = scanString(s, i + 1);
      i = skipWs(s, i);
      if (s[i] !== ":") throw jsonError(s, i, "« : » attendu");
      let val: Json;
      [val, i] = scanOnce(s, skipWs(s, i + 1));
      put(obj, key, val);
      i = skipWs(s, i);
      if (s[i] === "}") return [obj, i + 1];
      if (s[i] !== ",") throw jsonError(s, i, "« , » ou « } » attendu");
      i = skipWs(s, i + 1);
    }
  }
  if (ch === "[") {
    const arr: Json[] = [];
    i = skipWs(s, i + 1);
    if (s[i] === "]") return [arr, i + 1];
    for (;;) {
      let val: Json;
      [val, i] = scanOnce(s, i);
      arr.push(val);
      i = skipWs(s, i);
      if (s[i] === "]") return [arr, i + 1];
      if (s[i] !== ",") throw jsonError(s, i, "« , » ou « ] » attendu");
      i = skipWs(s, i + 1);
    }
  }
  for (const [word, val] of [["null", null], ["true", true], ["false", false], ["NaN", NaN], ["Infinity", Infinity], ["-Infinity", -Infinity]] as [string, Json][]) {
    if (s.startsWith(word, i)) return [val, i + word.length];
  }
  NUMBER.lastIndex = i;
  const m = NUMBER.exec(s);
  if (m) return [Number(m[0]), i + m[0].length];
  throw jsonError(s, i);
}

/** json.JSONDecoder().raw_decode(s, i) : une valeur JSON qui commence en i. */
function rawDecode(s: string, i: number): [Json, number] {
  return scanOnce(s, i);
}

/** json.loads(s). */
export function loads(s: string): Json {
  const [v, end] = scanOnce(s, skipWs(s, 0));
  if (skipWs(s, end) !== s.length) throw jsonError(s, end, "texte en trop apres la valeur JSON");
  return v;
}

/** Les erreurs de l'arbre indente deviennent des CompactError, comme en Python. */
function guarded<A extends unknown[], R>(fn: (...a: A) => R): (...a: A) => R {
  return (...a: A) => {
    try {
      return fn(...a);
    } catch (e) {
      if (e instanceof TreeIndentedError) throw err(e.message);
      throw e;
    }
  };
}

// ------------------------------------------------------------ cellules

function cells(o: Obj, cols: string[]): string {
  const blocks: string[][] = [];
  const out = cols.map((c) => cell(o[c], blocks));
  for (const [k, v] of Object.entries(o)) if (!cols.includes(k)) out.push(`${iname(k)}=${cell(v, blocks)}`);
  if (blocks.length) throw err("texte multiligne : forme non adaptee");
  return out.length ? out.join(" ") : ".";
}

function uncells(line: string, cols: Json[], n: number): Obj {
  let toks = rawTokens(pyStrip(line));
  if (toks.length === 1 && toks[0] === ".") toks = [];
  if (toks.length < cols.length) throw err(`ligne ${n} : ${cols.length} valeurs attendues`);
  const obj: Obj = {};
  cols.forEach((c, k) => {
    const [val, blk] = cellIn(toks[k]);
    if (blk !== null) throw err(`ligne ${n} : bloc non permis ici`);
    put(obj, String(c), val);
  });
  for (const t of toks.slice(cols.length)) {
    const [name, raw] = named(t);
    put(obj, name, raw ? cellIn(raw)[0] : "");
  }
  return obj;
}

function rootFields(d: Obj, skip: string[]): string[] {
  const extra = Object.entries(d).filter(([k]) => !skip.includes(k));
  if (!extra.length) return [];
  const blocks: string[][] = [];
  const line = "@@ " + extra.map(([k, v]) => `${iname(k)}=${cell(v, blocks)}`).join(" ");
  if (blocks.length) throw err("texte multiligne a la racine : forme non adaptee");
  return [line];
}

function readRootFields(line: string): Obj {
  const out: Obj = {};
  for (const t of rawTokens(pyStrip(line.slice(3)))) {
    const [name, raw] = named(t);
    put(out, name, raw ? cellIn(raw)[0] : "");
  }
  return out;
}

function head(lines: string[]): [Obj, number] {
  if (lines.length && lines[0].startsWith("@@ ")) return [readRootFields(lines[0]), 1];
  return [{}, 0];
}

// ------------------------------------------------------------ dates (strptime / strftime)

const TIME_KEYS = ["t", "time", "timestamp", "ts", "date", "datetime", "heure", "instant"];
const ISO_FORMATS = ["%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S+00:00",
  "%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M", "%Y-%m-%d"];
const DIRECTIVES: Record<string, string> = {
  Y: "(\\d\\d\\d\\d)", m: "(1[0-2]|0[1-9]|[1-9])", d: "(3[01]|[12]\\d|0[1-9]|[1-9]| [1-9])",
  H: "(2[0-3]|[0-1]\\d|\\d| \\d)", M: "([0-5]\\d|\\d)", S: "(6[0-1]|[0-5]\\d|\\d)",
};
// Python 3.13 : %OH, %OM, %OS, %Od, %Om ont un motif vide en locale C (rien n'est lu).
const EMPTY_O = new Set(["OH", "OM", "OS", "Od", "Oe", "Om"]);

function utc(y: number, mo: number, d: number, h: number, mi: number, s: number): number {
  const t = new Date(0);
  t.setUTCFullYear(y, mo - 1, d);
  t.setUTCHours(h, mi, s, 0);
  if (t.getUTCFullYear() !== y || t.getUTCMonth() !== mo - 1 || t.getUTCDate() !== d || s > 59) throw err("date invalide");
  return t.getTime();
}

const YEAR_ONE = utc(1, 1, 1, 0, 0, 0);
const YEAR_END = utc(9999, 12, 31, 23, 59, 59);

/**
 * datetime.strptime(s, fmt) en millisecondes UTC (Python 3.13). Une directive
 * suit `%[-_0#]*[0-9]*[OE]?.` : drapeaux et largeur ne changent rien a la
 * lecture ; `^` est refuse, comme par Python.
 */
function strptime(s: string, fmt: string): number {
  let re = "";
  const order: string[] = [];
  for (let i = 0; i < fmt.length; i += 1) {
    const ch = fmt[i];
    if (ch === "%") {
      let k = i + 1;
      while (k < fmt.length && "-_0#".includes(fmt[k])) k += 1;
      while (k < fmt.length && fmt[k] >= "0" && fmt[k] <= "9") k += 1;
      let key = "";
      if (k < fmt.length && (fmt[k] === "O" || fmt[k] === "E")) key = fmt[k++];
      if (k < fmt.length) key += fmt[k++];
      i = k - 1;
      if (key === "e") key = "d"; // %e : meme groupe que %d
      if (key === "%") re += "%";
      else if (EMPTY_O.has(key)) continue;
      else if (has(DIRECTIVES, key)) {
        if (order.includes(key)) throw err(`format de date : %${key} en double`);
        re += DIRECTIVES[key];
        order.push(key);
      } else throw err(`format de date non pris en charge : %${key}`);
    } else if (new RegExp(SP).test(ch)) {
      while (i + 1 < fmt.length && new RegExp(SP).test(fmt[i + 1])) i += 1;
      re += `${SP}+`;
    } else re += ch.replace(/[.*+?^${}()|[\]\\\/-]/g, "\\$&");
  }
  const m = new RegExp(`^${re}$`, "i").exec(s);
  if (!m) throw err(`date ${JSON.stringify(s)} hors du format ${JSON.stringify(fmt)}`);
  const f: Record<string, number> = { Y: 1900, m: 1, d: 1, H: 0, M: 0, S: 0 };
  order.forEach((d, k) => (f[d] = Number(m[k + 1].trim())));
  return utc(f.Y, f.m, f.d, f.H, f.M, f.S);
}

/**
 * datetime.strftime(fmt), comme glibc : `%[_-0^#]*[0-9]*[EO]?c`. Le dernier de
 * `_`, `-`, `0` choisit le remplissage ; la largeur complete avec des zeros
 * (`0`, ou sans drapeau) ou des espaces. %Y n'a pas de zeros devant.
 */
function strftime(ms: number, fmt: string): string {
  if (!(ms >= YEAR_ONE && ms <= YEAR_END)) throw err("date hors de l'intervalle des annees 1 a 9999");
  const t = new Date(ms);
  let out = "";
  for (let i = 0; i < fmt.length; i += 1) {
    if (fmt[i] !== "%") {
      out += fmt[i];
      continue;
    }
    let k = i + 1;
    let pad = "";
    while (k < fmt.length && "_-0^#".includes(fmt[k])) {
      if ("_-0".includes(fmt[k])) pad = fmt[k];
      k += 1;
    }
    let width = 0;
    while (k < fmt.length && fmt[k] >= "0" && fmt[k] <= "9") {
      width = width * 10 + Number(fmt[k++]);
      if (width > 1024) throw err("format de date : largeur trop grande");
    }
    let mod = "";
    if (k < fmt.length && (fmt[k] === "E" || fmt[k] === "O")) mod = fmt[k++];
    const c = fmt[k];
    const directive = fmt.slice(i, k + 1);
    i = k;
    const fill = (text: string): string => {
      const delta = width - text.length;
      return delta > 0 ? (pad === "0" ? "0" : " ").repeat(delta) + text : text;
    };
    const num = (digits: number, v: number): string => {
      let text = String(v);
      const padding = Math.max(digits, width) - text.length;
      if (pad !== "-" && padding > 0) text = (pad === "_" ? " " : "0").repeat(padding) + text;
      return fill(text);
    };
    const values: Record<string, number> = {
      m: t.getUTCMonth() + 1, d: t.getUTCDate(), H: t.getUTCHours(), M: t.getUTCMinutes(), S: t.getUTCSeconds(),
    };
    if (c === "Y" && mod !== "O") out += num(1, t.getUTCFullYear());
    else if (c !== undefined && has(values, c) && mod !== "E") out += num(2, values[c]);
    else if (c === "e" && mod !== "E") {
      if (pad === "") pad = "_"; // jour sur 2, complete d'espaces par defaut
      out += num(2, t.getUTCDate());
    }
    else if (c === "%" && mod === "") out += fill("%");
    else throw err(`format de date non pris en charge : ${directive}`);
  }
  return out;
}

function isoFormat(s: string): string | null {
  for (const f of ISO_FORMATS) {
    try {
      if (strftime(strptime(s, f), f) === s) return f;
    } catch {
      continue;
    }
  }
  return null;
}

// ------------------------------------------------------------ serie temporelle

function seriesParts(data: Json): [string, Json[], Obj] {
  if (Array.isArray(data)) return ["_", data, {}];
  if (isObj(data)) {
    const lists = Object.keys(data).filter((k) => {
      const v = data[k];
      return Array.isArray(v) && v.length >= 3 && v.every(isObj);
    });
    if (lists.length === 1 && NAME.test(lists[0])) {
      const root: Obj = {};
      for (const [k, v] of Object.entries(data)) if (k !== lists[0]) put(root, k, v);
      return [lists[0], data[lists[0]] as Json[], root];
    }
  }
  throw err("pas une serie");
}

function encodeSerie0(data: Json): string {
  const [name, pts0, root] = seriesParts(data);
  if (pts0.length < 3 || !pts0.every(isObj)) throw err("pas une serie");
  const pts = pts0 as Obj[];
  const keys = Object.keys(pts[0]);
  if (pts.some((p) => Object.keys(p).join("\u0000") !== keys.join("\u0000") || Object.keys(p).length !== keys.length)) {
    throw err("serie : champs differents d'un point a l'autre");
  }
  const tkey = keys.find((k) => TIME_KEYS.includes(k.toLowerCase()));
  if (tkey === undefined) throw err("serie : pas de champ de temps");
  const ts = pts.map((p) => p[tkey]);
  let fmt: string | null = null;
  let step: number;
  let de: string;
  if (ts.every((t) => typeof t === "number" && Number.isInteger(t))) {
    const n = ts as number[];
    const start = n[0];
    step = n[1] - n[0];
    if (n.some((t, i) => t !== start + i * step)) throw err("serie : pas irregulier");
    de = J(start);
  } else if (ts.every((t) => typeof t === "string")) {
    const s = ts as string[];
    fmt = isoFormat(s[0]);
    if (!fmt || s.some((t) => isoFormat(t) !== fmt)) throw err("serie : dates de formats differents");
    const f = fmt;
    const d0 = strptime(s[0], f);
    step = Math.trunc((strptime(s[1], f) - d0) / 1000);
    if (s.some((t, i) => strftime(d0 + i * step * 1000, f) !== t)) throw err("serie : pas irregulier");
    de = s[0];
  } else {
    throw err("serie : temps ni entier ni date ISO");
  }
  const cols = keys.filter((k) => k !== tkey);
  // le « : » qui ouvre les colonnes est un mot a lui seul : jamais colle a une valeur
  const h = `@serie ${name}[${pts.length}] ${iname(tkey)} de=${fmt ? cell(de, []) : de} pas=${step}` +
    (fmt ? ` format=${cell(fmt, [])}` : "") + " :" + cols.map((c) => ` ${iname(c)}`).join("");
  const lines = [...rootFields(root, []), h];
  for (const p of pts) {
    const o: Obj = {};
    for (const c of cols) put(o, c, p[c]);
    lines.push(cells(o, cols));
  }
  return lines.join("\n");
}

function decodeSerie0(text: string): Json {
  const lines = text.split("\n");
  const [root, i] = head(lines);
  const h = i < lines.length ? lines[i] : "";
  if (!h.startsWith("@serie ") || !h.includes(":")) throw err(`ligne ${i + 1} : en-tete de serie illisible`);
  const toks = rawTokens(h.slice("@serie ".length));
  const colon = toks.indexOf(":");
  if (colon < 0) throw err(`ligne ${i + 1} : « : » attendu avant les colonnes`);
  const cols = toks.slice(colon + 1).map((c) => cellIn(c)[0]);
  const mm = new RegExp(`^(${S}+)\\[(\\d+)\\]$`).exec(toks[0]);
  if (!mm || toks.length < 4) throw err(`ligne ${i + 1} : en-tete de serie illisible`);
  const name = mm[1];
  const n = Number(mm[2]);
  const tkey = String(cellIn(toks[1])[0]);
  const nm: Record<string, string> = {};
  for (const t of toks.slice(2, Math.max(2, colon))) {
    const [k, v] = named(t);
    nm[k] = v;
  }
  if (!has(nm, "pas")) throw err(`ligne ${i + 1} : « pas= » attendu`);
  const step = pyInt(nm.pas);
  const fmt = has(nm, "format") ? cellIn(nm.format)[0] : null;
  const rows = lines.slice(i + 1);
  if (rows.length !== n) throw err(`serie : ${n} points annonces, ${rows.length} ecrits`);
  if (!has(nm, "de")) throw err(`ligne ${i + 1} : « de= » attendu`);
  const times: Json[] = [];
  if (pyTruthy(fmt)) {
    const de = cellIn(nm.de)[0];
    if (typeof fmt !== "string" || typeof de !== "string") throw err("serie : format et debut : texte attendu");
    const d0 = strptime(de, fmt);
    for (let k = 0; k < n; k += 1) times.push(strftime(d0 + k * step * 1000, fmt));
  } else {
    let start = loads(nm.de);
    if (typeof start === "boolean") start = Number(start);
    for (let k = 0; k < n; k += 1) {
      if (typeof start !== "number") throw err("serie : debut : nombre attendu");
      times.push(start + k * step);
    }
  }
  const pts: Obj[] = rows.map((row, k) => ({ [tkey]: times[k], ...uncells(row, cols, i + 2 + k) }));
  if (name === "_") return pts;
  return { ...root, [name]: pts };
}

// ------------------------------------------------------------ graphe

const NODE_KEYS = ["nodes", "noeuds", "vertices"];
const EDGE_KEYS = ["edges", "links", "aretes"];
const ENDS: [string, string][] = [["source", "target"], ["from", "to"], ["src", "dst"]];

function encodeGraphe0(data: Json): string {
  if (!isObj(data)) throw err("pas un graphe");
  const nk = NODE_KEYS.find((k) => has(data, k) && Array.isArray(data[k]));
  const ek = EDGE_KEYS.find((k) => has(data, k) && Array.isArray(data[k]));
  if (!nk || !ek || !(data[ek] as Json[]).length || ![...(data[ek] as Json[]), ...(data[nk] as Json[])].every(isObj)) {
    throw err("pas un graphe");
  }
  const nodes = data[nk] as Obj[];
  const edges = data[ek] as Obj[];
  const ends = ENDS.find((p) => edges.every((e) => has(e, p[0]) && has(e, p[1])));
  if (!ends || !edges.every((e) => {
    const a = e[ends[0]];
    const b = e[ends[1]];
    return typeof a === "string" && typeof b === "string" && !a.includes(">") && a !== "" && b !== "";
  })) {
    throw err("graphe : aretes sans source/cible textuelles");
  }
  const ncols = nodes.length ? Object.keys(nodes[0]).filter((k) => nodes.every((x) => has(x, k))) : [];
  const ecols = Object.keys(edges[0]).filter((k) => !ends.includes(k) && edges.every((x) => has(x, k)));
  const lines = rootFields(data, [nk, ek]);
  lines.push(`@noeuds ${nk}[${nodes.length}]:` + ncols.map((c) => ` ${iname(c)}`).join(""));
  for (const x of nodes) lines.push(cells(x, ncols));
  lines.push(`@aretes ${ek}[${edges.length}] ${ends[0]}>${ends[1]}:` + ecols.map((c) => ` ${iname(c)}`).join(""));
  for (const e of edges) {
    // « a>b » : un seul mot ; une extremite qui le casserait (espace, « > »...) est refusee
    const a = cell(e[ends[0]], []);
    const b = cell(e[ends[1]], []);
    if (a.startsWith('"') || b.startsWith('"')) throw err("graphe : identifiant de noeud a guillemets");
    const o: Obj = {};
    for (const [k, v] of Object.entries(e)) if (!ends.includes(k)) put(o, k, v);
    const rest = cells(o, ecols);
    lines.push(`${a}>${b}` + (rest === "." ? "" : " " + rest));
  }
  return lines.join("\n");
}

function decodeGraphe0(text: string): Json {
  const lines = text.split("\n");
  const [root, i] = head(lines);
  let m = new RegExp(`^@noeuds (${S}+)\\[(\\d+)\\]:([^\\n]*)$`).exec(i < lines.length ? lines[i] : "");
  if (!m) throw err(`ligne ${i + 1} : « @noeuds » attendu`);
  const nk = m[1];
  const nn = Number(m[2]);
  const ncols = pySplit(m[3]).map((c) => cellIn(c)[0]);
  const nodes: Obj[] = [];
  for (let k = 0; k < nn; k += 1) {
    if (i + 1 + k >= lines.length) throw err(`ligne ${i + 2 + k} : noeud attendu`);
    nodes.push(uncells(lines[i + 1 + k], ncols, i + 2 + k));
  }
  const j = i + 1 + nn;
  m = new RegExp(`^@aretes (${S}+)\\[(\\d+)\\] (${S}+)>(${S}+):([^\\n]*)$`).exec(j < lines.length ? lines[j] : "");
  if (!m) throw err(`ligne ${j + 1} : « @aretes » attendu`);
  const ek = m[1];
  const ne = Number(m[2]);
  const sKey = m[3];
  const tKey = m[4];
  const ecols = pySplit(m[5]).map((c) => cellIn(c)[0]);
  if (lines.length !== j + 1 + ne) throw err(`graphe : ${ne} aretes annoncees, ${lines.length - j - 1} ecrites`);
  const edges: Obj[] = lines.slice(j + 1).map((line, k) => {
    const sp = line.indexOf(" ");
    const hd = sp < 0 ? line : line.slice(0, sp);
    const rest = sp < 0 ? "" : line.slice(sp + 1);
    const gt = hd.indexOf(">");
    const a = gt < 0 ? hd : hd.slice(0, gt);
    const b = gt < 0 ? "" : hd.slice(gt + 1);
    if (gt < 0 || !a || !b) throw err(`ligne ${j + 2 + k} : « source>cible » attendu`);
    const e: Obj = {};
    put(e, sKey, cellIn(a)[0]);
    put(e, tKey, cellIn(b)[0]);
    for (const [kk, v] of Object.entries(uncells(rest || ".", ecols, j + 2 + k))) put(e, kk, v);
    return e;
  });
  const out: Obj = { ...root };
  put(out, nk, nodes);
  put(out, ek, edges);
  return out;
}

// ------------------------------------------------------------ conversation

function messages(data: Json): [string | null, Json[], Obj] {
  if (Array.isArray(data)) return [null, data, {}];
  if (isObj(data) && has(data, "messages") && Array.isArray(data.messages)) {
    const root: Obj = {};
    for (const [k, v] of Object.entries(data)) if (k !== "messages") put(root, k, v);
    return ["messages", data.messages, root];
  }
  throw err("pas une conversation");
}

function encodeConversation0(data: Json): string {
  const [key, msgs, root] = messages(data);
  if (!msgs.length || !msgs.every((m) => isObj(m) && typeof m.role === "string" && has(m, "role") && NAME.test(m.role))) {
    throw err("conversation : messages sans role");
  }
  const lines = [...rootFields(root, []), key ? "@messages" : "@conversation"];
  for (const msg of msgs as Obj[]) {
    let h = "#" + (msg.role as string);
    const hasContent = has(msg, "content");
    const content = hasContent ? msg.content : null;
    let extra: [string, Json][] = Object.entries(msg).filter(([k]) => k !== "role" && k !== "content");
    if (!hasContent) h += " !"; // message sans champ content
    else if (typeof content !== "string") extra = [["content", content], ...extra];
    const blocks: string[][] = [];
    h += extra.map(([k, v]) => ` ${iname(k)}=${cell(v, blocks)}`).join("");
    if (blocks.length) throw err("conversation : champ multiligne hors du texte");
    lines.push(h);
    if (hasContent && typeof content === "string") {
      // Le texte est ecrit BRUT ; une ligne qui commence par « # » ou « \ » est protegee par « \ ».
      for (const ln of content.split("\n")) lines.push(ln.startsWith("#") || ln.startsWith("\\") ? "\\" + ln : ln);
    }
  }
  return lines.join("\n");
}

function decodeConversation0(text: string): Json {
  const lines = text.split("\n");
  const [root, i] = head(lines);
  if (i >= lines.length || (lines[i] !== "@conversation" && lines[i] !== "@messages")) {
    throw err(`ligne ${i + 1} : « @conversation » attendu`);
  }
  const wrapped = lines[i] === "@messages";
  const msgs: Obj[] = [];
  let cur: Obj | null = null;
  let body: string[] | null = null;
  const close = () => {
    if (cur !== null) {
      if (body !== null) put(cur, "content", body.join("\n"));
      msgs.push(cur);
    }
  };
  lines.slice(i + 1).forEach((ln, k) => {
    const n = i + 2 + k;
    if (ln.startsWith("#")) {
      close();
      const toks = rawTokens(ln.slice(1));
      if (!toks.length || !NAME.test(toks[0])) throw err(`ligne ${n} : « #role » attendu`);
      const c: Obj = { role: toks[0] };
      let rest = toks.slice(1);
      const noContent = rest.length > 0 && rest[0] === "!";
      if (noContent) rest = rest.slice(1);
      for (const t of rest) {
        const [name, raw] = named(t);
        put(c, name, raw ? cellIn(raw)[0] : "");
      }
      cur = c;
      body = noContent || has(c, "content") ? null : [];
    } else {
      if (cur === null || body === null) throw err(`ligne ${n} : texte hors d'un message`);
      body.push(ln.startsWith("\\") ? ln.slice(1) : ln);
    }
  });
  close();
  if (!wrapped) {
    if (Object.keys(root).length) throw err("conversation : champs de racine sans « @messages »");
    return msgs;
  }
  return { ...root, messages: msgs };
}

// ------------------------------------------------------------ appels d'outils

function encodeAppels0(data: Json): string {
  let many: boolean;
  let calls: Json[];
  if (isObj(data)) [many, calls] = [false, [data]];
  else if (Array.isArray(data) && data.length) [many, calls] = [true, data];
  else throw err("pas un appel");
  const lines = [many ? "@appels" : "@appel"];
  const key = (k: string) => (NAME.test(k) ? k : J(k));
  for (const c of calls) {
    if (!(isObj(c) && typeof c.name === "string" && NAME.test(c.name) && isObj(c.arguments) &&
          Object.keys(c).slice(0, 2).join("\u0000") === "name\u0000arguments")) {
      throw err("appel : {name, arguments} attendu, dans cet ordre");
    }
    const args = Object.entries(c.arguments as Obj).map(([k, v]) => `${key(k)}=${J(v)}`).join(", ");
    const extra = Object.entries(c).slice(2).map(([k, v]) => `${key(k)}=${J(v)}`).join(" ");
    lines.push(`${c.name}(${args})` + (extra ? " " + extra : ""));
  }
  return lines.join("\n");
}

/** Paires cle=valeur JSON separees par « , » (ou espaces) jusqu'a `stop`. */
function kvList(s: string, i: number, stop: string | null, n: number): [Obj, number] {
  const out: Obj = {};
  for (;;) {
    while (i < s.length && " ,".includes(s[i])) i += 1;
    if (i >= s.length) {
      if (stop) throw err(`ligne ${n} : « ${stop} » manquant`);
      return [out, i];
    }
    if (stop && s[i] === stop) return [out, i + 1];
    let key: Json;
    if (s[i] === '"') {
      [key, i] = rawDecode(s, i);
    } else {
      const re = /[A-Za-z_][A-Za-z0-9_.]*/y;
      re.lastIndex = i;
      const m = re.exec(s);
      if (!m) throw err(`ligne ${n} : nom d'argument attendu`);
      key = m[0];
      i += m[0].length;
    }
    const k = String(key);
    if (i >= s.length || s[i] !== "=") throw err(`ligne ${n} : « = » attendu apres ${JSON.stringify(k)}`);
    let val: Json;
    try {
      [val, i] = rawDecode(s, i + 1);
    } catch {
      throw err(`ligne ${n} : valeur JSON attendue pour ${JSON.stringify(k)}`);
    }
    if (has(out, k)) throw err(`ligne ${n} : ${JSON.stringify(k)} en double`);
    put(out, k, val);
  }
}

function decodeAppels0(text: string): Json {
  const lines = text.split("\n");
  if (lines[0] !== "@appel" && lines[0] !== "@appels") throw err("ligne 1 : « @appel » ou « @appels » attendu");
  const calls: Obj[] = lines.slice(1).map((ln, k) => {
    const n = k + 2;
    const m = /^([A-Za-z_][A-Za-z0-9_.]*)\(/.exec(ln);
    if (!m) throw err(`ligne ${n} : « nom(...) » attendu`);
    const [args, i] = kvList(ln, m[0].length, ")", n);
    const [extra] = kvList(ln, i, null, n);
    return { name: m[1], arguments: args, ...extra };
  });
  if (lines[0] === "@appel") {
    if (calls.length !== 1) throw err("« @appel » : un seul appel attendu");
    return calls[0];
  }
  return calls;
}

// ------------------------------------------------------------ matrice

const num = (v: Json): boolean => typeof v === "number" && Number.isFinite(v);

function encodeMatrice0(data: Json): string {
  if (Array.isArray(data) && data.length && data.every(num)) return `@vecteur ${data.length}\n` + data.map(J).join(" ");
  if (Array.isArray(data) && data.length && data.every((r) => Array.isArray(r) && r.length && r.every(num)) &&
      new Set(data.map((r) => (r as Json[]).length)).size === 1) {
    const rows = data as Json[][];
    return `@matrice ${rows.length}x${rows[0].length}\n` + rows.map((r) => r.map(J).join(" ")).join("\n");
  }
  throw err("pas un vecteur ni une matrice de nombres");
}

function decodeMatrice0(text: string): Json {
  const lines = text.split("\n");
  let m = /^@vecteur (\d+)$/.exec(lines[0]);
  if (m) {
    const vals = pySplit(lines.slice(1).join(" ")).map(loads);
    if (vals.length !== Number(m[1]) || !vals.every(num)) throw err("vecteur : taille ou nombre illisible");
    return vals;
  }
  m = /^@matrice (\d+)x(\d+)$/.exec(lines[0]);
  if (!m) throw err("ligne 1 : « @vecteur N » ou « @matrice RxC » attendu");
  const rows = lines.slice(1).map((ln) => pySplit(ln).map(loads));
  if (rows.length !== Number(m[1]) || rows.some((r) => r.length !== Number(m![2]))) {
    throw err("matrice : dimensions differentes de l'en-tete");
  }
  return rows;
}

// ------------------------------------------------------------ mixte

const MKEY = new RegExp(`^[^${WS}"?=#\\-\\[\\]][^${WS}"]*$`);
const MNAME = /^[A-Za-z_][A-Za-z0-9_.\-]*$/;
const onlyUnknownKey = (x: Obj) => Object.keys(x).length === 1 && has(x, "$unknown");

function mkey(k: string): string {
  if (k && MKEY.test(k) && !k.endsWith(":") && !k.includes(": ") && !/\[\d+\]$/.test(k)) return k;
  return J(k);
}

const mcol = (k: string) => (MNAME.test(k) ? k : J(k));

function tableOk(v: Json): v is Obj[] {
  return Array.isArray(v) && v.length >= 2 && v.every((x) => isObj(x) && Object.keys(x).length > 0 && !onlyUnknownKey(x));
}

function encodeMixte0(data: Json): string {
  const lines: string[] = [];
  const table = (key: string, rows: Obj[], ind: string) => {
    const cols = Object.keys(rows[0]).filter((k) => rows.every((r) => has(r, k)));
    lines.push(`${ind}${key}[${rows.length}]:` + cols.map((c) => ` ${mcol(c)}`).join(""));
    for (const r of rows) {
      const cs = [...cols.map((c) => J(r[c])), ...Object.entries(r).filter(([k]) => !cols.includes(k)).map(([k, v]) => `${mcol(k)}=${J(v)}`)];
      lines.push(ind + "  " + (cs.length ? cs.join(" ") : "."));
    }
  };
  const obj = (d: Obj, ind: string) => {
    for (const [k, v] of Object.entries(d)) {
      const key = mkey(k);
      if (tableOk(v)) table(key, v, ind);
      else if (isObj(v) && Object.keys(v).length && !onlyUnknownKey(v)) {
        lines.push(`${ind}${key}:`);
        obj(v, ind + "  ");
      } else if (Array.isArray(v) && v.length && v.some((x) => isObj(x) || Array.isArray(x))) {
        lines.push(`${ind}${key}:`);
        for (const x of v) lines.push(`${ind}  - ${J(x)}`);
      } else lines.push(`${ind}${key}: ${J(v)}`);
    }
  };
  if (isObj(data) && Object.keys(data).length && !onlyUnknownKey(data)) obj(data, "");
  else if (tableOk(data)) table("", data, "");
  else return "= " + J(data);
  return lines.join("\n");
}

/** Valeurs JSON separees par des espaces, puis des « nom=valeur ». */
function jsonSeq(s: string, i: number, n: number): [Json[], Obj] {
  const vals: Json[] = [];
  const nm: Obj = {};
  for (;;) {
    while (i < s.length && s[i] === " ") i += 1;
    if (i >= s.length) return [vals, nm];
    const re = /(?:"(?:[^"\\\n]|\\[^\n])*"|[A-Za-z_][A-Za-z0-9_.\-]*)=/y;
    re.lastIndex = i;
    const m = re.exec(s);
    if (m) {
      let key = m[0].slice(0, -1);
      if (key.startsWith('"')) key = String(loads(key));
      let v: Json;
      try {
        [v, i] = rawDecode(s, i + m[0].length);
      } catch {
        throw err(`ligne ${n} : valeur JSON attendue apres ${key}=`);
      }
      put(nm, key, v);
      continue;
    }
    if (Object.keys(nm).length) throw err(`ligne ${n} : valeur apres un champ nom=valeur`);
    let v: Json;
    try {
      [v, i] = rawDecode(s, i);
    } catch {
      throw err(`ligne ${n} : valeur JSON attendue : ${JSON.stringify(s.slice(i, i + 40))}`);
    }
    vals.push(v);
  }
}

const indentOf = (ln: string) => lstripSpaces(ln);

function decodeMixte0(text: string): Json {
  const lines = text.split("\n");
  let pos = 0;
  const headReP = new RegExp(`^("(?:[^"\\\\\\n]|\\\\[^\\n])*"|[^${WS}"]*?)\\[(\\d+)\\]:([^\\n]*)$`);

  const readTable = (body: string, ind: number): Obj[] => {
    const m = headReP.exec(body);
    if (!m) throw err(`ligne ${pos} : en-tete de table illisible`);
    const cols = rawTokens(m[3]).map((t) => (t.startsWith('"') ? String(loads(t)) : t));
    const rows: Obj[] = [];
    for (let k = 0; k < Number(m[2]); k += 1) {
      if (pos >= lines.length || indentOf(lines[pos]) !== ind + 2) {
        throw err(`ligne ${pos + 1} : ligne de table attendue (indentation ${ind + 2})`);
      }
      const row = lines[pos].slice(ind + 2);
      pos += 1;
      const [vals, nm] = pyStrip(row) !== "." ? jsonSeq(row, 0, pos) : [[], {} as Obj];
      if (vals.length !== cols.length) throw err(`ligne ${pos} : ${cols.length} valeurs attendues, ${vals.length} lues`);
      const r: Obj = {};
      cols.forEach((c, x) => put(r, c, vals[x]));
      for (const [k2, v] of Object.entries(nm)) put(r, k2, v);
      rows.push(r);
    }
    return rows;
  };

  const keyOf = (body: string, n: number): [string, string] => {
    if (body.startsWith('"')) {
      const [key, j] = rawDecode(body, 0);
      return [String(key), body.slice(j)];
    }
    const m = /^([^\n]*?)(:(?: |$)|\[\d+\]:)/.exec(body);
    if (!m || !m[1]) throw err(`ligne ${n} : « cle: valeur » attendu`);
    return [m[1], body.slice(m[1].length)];
  };

  const obj = (ind: number): Obj => {
    const out: Obj = {};
    while (pos < lines.length) {
      const ln = lines[pos];
      if (!pyStrip(ln)) {
        pos += 1;
        continue;
      }
      if (indentOf(ln) < ind) break;
      if (indentOf(ln) > ind) throw err(`ligne ${pos + 1} : indentation inattendue`);
      const body = ln.slice(ind);
      pos += 1;
      const n = pos;
      const [key, rest] = keyOf(body, n);
      if (has(out, key)) throw err(`ligne ${n} : cle en double ${JSON.stringify(key)}`);
      if (/^\[\d+\]:/.test(rest)) {
        put(out, key, body.startsWith('"') ? readTable(J(key) + rest, ind) : readTable(body, ind));
      } else if (rest === ":") {
        if (pos < lines.length && lines[pos].slice(ind + 2, ind + 4) === "- " && indentOf(lines[pos]) === ind + 2) {
          const items: Json[] = [];
          while (pos < lines.length && indentOf(lines[pos]) === ind + 2 && lines[pos].slice(ind + 2).startsWith("- ")) {
            try {
              items.push(loads(lines[pos].slice(ind + 4)));
            } catch {
              throw err(`ligne ${pos + 1} : valeur JSON attendue apres « - »`);
            }
            pos += 1;
          }
          put(out, key, items);
        } else put(out, key, obj(ind + 2));
      } else if (rest.startsWith(": ")) {
        try {
          put(out, key, loads(rest.slice(2)));
        } catch {
          throw err(`ligne ${n} : valeur JSON attendue : ${JSON.stringify(rest.slice(2, 42))}`);
        }
      } else throw err(`ligne ${n} : « : » attendu apres la cle`);
    }
    return out;
  };

  if (text.startsWith("= ")) return loads(text.slice(2));
  if (headReP.test(lines[0]) && lines[0].startsWith("[")) {
    pos = 1;
    const rows = readTable(lines[0], 0);
    if (lines.slice(pos).some((ln) => pyStrip(ln))) throw err(`ligne ${pos + 1} : texte en trop`);
    return rows;
  }
  const result = obj(0);
  if (pos < lines.length && lines.slice(pos).some((ln) => pyStrip(ln))) throw err(`ligne ${pos + 1} : texte en trop`);
  return result;
}

// ------------------------------------------------------------ changements

const OPS: Record<string, string> = { replace: "~", add: "+", remove: "-", move: ">", copy: "&", test: "=" };
const SYM: Record<string, string> = Object.fromEntries(Object.entries(OPS).map(([k, v]) => [v, k]));
const WANT: Record<string, string[]> = {
  replace: ["op", "path", "value"], add: ["op", "path", "value"], test: ["op", "path", "value"],
  remove: ["op", "path"], move: ["op", "from", "path"], copy: ["op", "from", "path"],
};

const path = (p: string) => (p && !p.includes(" ") && !p.startsWith('"') && !p.includes("\n") && !p.includes("\t") ? p : J(p));

function encodeChangements0(data: Json): string {
  if (!Array.isArray(data) || !data.length) throw err("pas une liste d'operations");
  const lines = ["@changements"];
  for (const op of data) {
    if (!isObj(op) || typeof op.op !== "string" || !has(OPS, op.op) || typeof op.path !== "string" || !has(op, "path")) {
      throw err("operation JSON Patch attendue");
    }
    const kind = op.op;
    const want = WANT[kind];
    if (Object.keys(op).sort().join("\u0000") !== [...want].sort().join("\u0000")) {
      throw err(`operation ${kind} : champs ${JSON.stringify(want)} attendus`);
    }
    if (kind === "move" || kind === "copy") {
      if (typeof op.from !== "string") throw err("from : texte attendu");
      lines.push(`${OPS[kind]} ${path(op.from)} ${path(op.path)}`);
    } else if (kind === "remove") lines.push(`- ${path(op.path)}`);
    else lines.push(`${OPS[kind]} ${path(op.path)} ${J(op.value)}`);
  }
  return lines.join("\n");
}

function decodeChangements0(text: string): Json {
  const lines = text.split("\n");
  if (lines[0] !== "@changements") throw err("ligne 1 : « @changements » attendu");
  const out: Obj[] = [];
  const pathAt = (s: string, i: number): [string, number] => {
    if (s.slice(i, i + 1) === '"') {
      const [p, j] = rawDecode(s, i);
      return [String(p), j];
    }
    let j = s.indexOf(" ", i);
    if (j < 0) j = s.length;
    return [s.slice(i, j), j];
  };
  lines.slice(1).forEach((ln, k) => {
    const n = k + 2;
    if ([...ln].length < 3 || !has(SYM, ln[0]) || ln[1] !== " ") throw err(`ligne ${n} : « ~ + - > & = » suivi d'un espace attendu`);
    const kind = SYM[ln[0]];
    const rest = ln.slice(2);
    const [p1, i] = pathAt(rest, 0);
    if (kind === "remove") {
      if (i !== rest.length) throw err(`ligne ${n} : texte en trop apres le chemin`);
      out.push({ op: kind, path: p1 });
      return;
    }
    if (i >= rest.length || rest[i] !== " ") throw err(`ligne ${n} : deuxieme element attendu`);
    if (kind === "move" || kind === "copy") {
      const [p2, j] = pathAt(rest, i + 1);
      if (j !== rest.length) throw err(`ligne ${n} : texte en trop`);
      out.push({ op: kind, from: p1, path: p2 });
    } else {
      let val: Json;
      let j: number;
      try {
        [val, j] = rawDecode(rest, i + 1);
      } catch {
        throw err(`ligne ${n} : valeur JSON attendue`);
      }
      if (j !== rest.length) throw err(`ligne ${n} : texte en trop apres la valeur`);
      out.push({ op: kind, path: p1, value: val });
    }
  });
  return out;
}

const esc = (k: string | number) => String(k).replace(/~/g, "~0").replace(/\//g, "~1");

/**
 * Operations JSON Patch qui transforment `old` en `next` (apply(old, diff) a
 * la valeur de `next`). Objets : champ par champ ; listes : element par
 * element, puis ajouts ou retraits en fin ; sinon remplacement.
 */
export function diff(old: Json, next: Json, at = ""): Obj[] {
  if (isObj(old) && isObj(next)) {
    const ops: Obj[] = [];
    for (const k of Object.keys(old)) {
      if (!has(next, k)) ops.push({ op: "remove", path: `${at}/${esc(k)}` });
      else ops.push(...diff(old[k], next[k], `${at}/${esc(k)}`));
    }
    for (const k of Object.keys(next)) if (!has(old, k)) ops.push({ op: "add", path: `${at}/${esc(k)}`, value: next[k] });
    return ops;
  }
  if (Array.isArray(old) && Array.isArray(next)) {
    const ops: Obj[] = [];
    for (let i = 0; i < Math.min(old.length, next.length); i += 1) ops.push(...diff(old[i], next[i], `${at}/${i}`));
    for (let i = old.length - 1; i > next.length - 1; i -= 1) ops.push({ op: "remove", path: `${at}/${i}` });
    for (let i = old.length; i < next.length; i += 1) ops.push({ op: "add", path: `${at}/-`, value: next[i] });
    return ops;
  }
  if (typeof old === typeof next && !isObj(old) && !Array.isArray(old) && !isObj(next) && !Array.isArray(next) && old === next) return [];
  return [{ op: "replace", path: at, value: next }];
}

function clone(v: Json): Json {
  if (Array.isArray(v)) return v.map(clone);
  if (isObj(v)) {
    const o: Obj = {};
    for (const [k, x] of Object.entries(v)) put(o, k, clone(x));
    return o;
  }
  return v;
}

/** == de Python entre valeurs JSON (True == 1, l'ordre des champs ne compte pas). */
export function pyEq(a: Json, b: Json): boolean {
  const scalarNum = (x: Json) => typeof x === "number" || typeof x === "boolean";
  if (scalarNum(a) && scalarNum(b)) return Number(a) === Number(b);
  if (a === null || b === null) return a === b;
  if (typeof a === "string" || typeof b === "string") return a === b;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => pyEq(x, b[i]));
  if (isObj(a) && isObj(b)) {
    const ka = Object.keys(a);
    return ka.length === Object.keys(b).length && ka.every((k) => has(b, k) && pyEq(a[k], b[k]));
  }
  return false;
}

/** Erreur d'une operation (KeyError, IndexError, ValueError, TypeError en Python). */
class Impossible extends Error {}

function listIndex(d: Json[], k: string, insert = false): number {
  let i: number;
  try {
    i = pyInt(k);
  } catch {
    throw new Impossible(`index invalide : ${JSON.stringify(k)}`);
  }
  if (i < 0) i += d.length;
  if (insert) return Math.max(0, Math.min(i, d.length));
  if (i < 0 || i >= d.length) throw new Impossible(`index hors de la liste : ${k}`);
  return i;
}

function step(d: Json, k: string): Json {
  if (Array.isArray(d)) return d[listIndex(d, k)];
  if (isObj(d)) {
    if (!has(d, k)) throw new Impossible(`champ absent : ${JSON.stringify(k)}`);
    return d[k];
  }
  throw new Impossible(`ni objet ni liste sous ${JSON.stringify(k)}`);
}

function field(op: Json, k: string): Json {
  if (!isObj(op) || !has(op, k)) throw new Impossible(`champ ${k} absent de l'operation`);
  return op[k];
}

/**
 * Applique des operations JSON Patch (add, remove, replace, move, copy, test)
 * a une copie de `doc`. Leve CompactError si une operation echoue.
 */
export function apply(doc: Json, ops: Json[]): Json {
  let d = clone(doc);
  const parts = (p: Json): string[] => {
    if (p === "") return [];
    if (typeof p !== "string" || !p.startsWith("/")) throw err(`chemin invalide : ${JSON.stringify(p)}`);
    return p.slice(1).split("/").map((x) => x.replace(/~1/g, "/").replace(/~0/g, "~"));
  };
  const parent = (x: Json, ps: string[]): Json => {
    for (const k of ps.slice(0, -1)) x = step(x, k);
    return x;
  };
  const get = (x: Json, ps: string[]): Json => {
    for (const k of ps) x = step(x, k);
    return x;
  };
  try {
    for (let op of ops) {
      const ps = parts(field(op, "path"));
      let kind = field(op, "op");
      if (kind === "move" || kind === "copy") {
        const value = get(d, parts(field(op, "from")));
        if (kind === "move") {
          const fp = parts(field(op, "from"));
          const par = parent(d, fp);
          if (!fp.length) throw new Impossible("chemin vide");
          const last = fp[fp.length - 1];
          if (Array.isArray(par)) par.splice(listIndex(par, last), 1);
          else if (isObj(par)) {
            if (!has(par, last)) throw new Impossible(`champ absent : ${JSON.stringify(last)}`);
            delete par[last];
          } else throw new Impossible("ni objet ni liste");
        }
        kind = "add";
        op = { op: "add", path: field(op, "path"), value: clone(value) };
      }
      if (kind === "test") {
        if (!pyEq(get(d, ps), field(op, "value"))) throw err(`test echoue : ${String(field(op, "path"))}`);
        continue;
      }
      if (!ps.length) {
        if (kind === "remove") throw err("retrait de la racine");
        d = clone(field(op, "value"));
        continue;
      }
      const par = parent(d, ps);
      const last = ps[ps.length - 1];
      if (Array.isArray(par)) {
        if (kind === "add") {
          if (last === "-") par.push(clone(field(op, "value")));
          else {
            const at = listIndex(par, last, true);
            par.splice(at, 0, clone(field(op, "value")));
          }
        } else if (kind === "remove") par.splice(listIndex(par, last), 1);
        else {
          const at = listIndex(par, last);
          par[at] = clone(field(op, "value"));
        }
      } else if (isObj(par)) {
        if (kind === "remove") {
          if (!has(par, last)) throw new Impossible(`champ absent : ${JSON.stringify(last)}`);
          delete par[last];
        } else if (kind === "replace" && !has(par, last)) {
          throw err(`replace sur un champ absent : ${String(field(op, "path"))}`);
        } else put(par, last, clone(field(op, "value")));
      } else {
        throw new Impossible("ni objet ni liste");
      }
    }
  } catch (e) {
    if (e instanceof Impossible) throw err(`operation impossible : ${e.message}`);
    throw e;
  }
  return d;
}

// ------------------------------------------------------------ relationnel

// Une cle nue peut contenir des espaces (« Release notes ») : elle va jusqu'au
// premier « : », comme en YAML. Entre guillemets si elle contient « : ».
const RKEY = new RegExp(`^[^${WS}"?=#\\-\\[\\]{>](?:(?:[^${WS}">\\[\\]]| )*[^${WS}">\\[\\]])?$`);

function rkeyBare(k: string): boolean {
  return !!k && RKEY.test(k) && !k.endsWith(":") && !k.includes(": ") && !k.includes("  ") && !/\[\d+\]$/.test(k);
}

const rkey = (k: string) => (rkeyBare(k) ? k : J(k));
const rcol = (k: string) => (rkeyBare(k) && !new RegExp(SP).test(k) ? k : J(k));
const isUnknownV = (v: Json): boolean => isObj(v) && Object.keys(v).length === 1 && has(v, "$unknown") && isObj(v.$unknown);
const nonEmpty = (x: Json) => (Array.isArray(x) ? x.length > 0 : isObj(x) ? Object.keys(x).length > 0 : false);

function rval(v: Json): string {
  if (isUnknownV(v)) {
    const d = (v as Obj).$unknown as Obj;
    return "?" + (Object.keys(d).length ? J(d) : "");
  }
  return J(v);
}

function regularTable(v: Json): string[] | null {
  if (!(Array.isArray(v) && v.length >= 2 && v.every((x) => isObj(x) && Object.keys(x).length > 0 && !isUnknownV(x)))) return null;
  const keys = Object.keys(v[0] as Obj);
  if ((v as Obj[]).some((x) => Object.keys(x).join("\u0000") !== keys.join("\u0000") || Object.keys(x).length !== keys.length)) return null;
  return keys;
}

function encodeRelationnel0(data: Json): string {
  const lines: string[] = [];
  const valueLines = (key: string, v: Json, ind: string) => {
    const p = [key];
    // 1. chemins condenses : objets a un seul champ, cles sans guillemets
    while (isObj(v) && Object.keys(v).length === 1 && !isUnknownV(v) && rkeyBare(p[p.length - 1]) && rkeyBare(Object.keys(v)[0])) {
      const k = Object.keys(v)[0];
      p.push(k);
      v = v[k];
    }
    const h = ind + (p.length > 1 ? p.join(">") : rkey(key));
    const cols = regularTable(v);
    if (cols !== null) {
      const rows = v as Obj[];
      lines.push(`${h}[${rows.length}]:` + cols.map((c) => ` ${rcol(c)}`).join(""));
      for (const x of rows) lines.push(ind + "  " + cols.map((c) => rval(x[c])).join(" "));
    } else if (Array.isArray(v) && v.length && v.some((x) => (isObj(x) || Array.isArray(x)) && nonEmpty(x) && !isUnknownV(x))) {
      lines.push(`${h}[${v.length}]:`);
      items(v, ind + "  ");
    } else if (isObj(v) && Object.keys(v).length && !isUnknownV(v)) {
      lines.push(`${h}:`);
      obj(v, ind + "  ");
    } else lines.push(`${h}: ${rval(v)}`);
  };
  const obj = (d: Obj, ind: string) => {
    for (const [k, v] of Object.entries(d)) valueLines(k, v, ind);
  };
  const items = (seq: Json[], ind: string) => {
    for (const x of seq) {
      if (isObj(x) && Object.keys(x).length && !isUnknownV(x)) {
        const start = lines.length;
        obj(x, ind + "  ");
        lines[start] = ind + "- " + lines[start].slice(ind.length + 2);
      } else lines.push(`${ind}- ${rval(x)}`);
    }
  };
  if (isObj(data) && Object.keys(data).length && !isUnknownV(data)) {
    obj(data, "");
    return lines.join("\n");
  }
  const cols = regularTable(data);
  if (cols !== null) {
    const rows = data as Obj[];
    lines.push(`[${rows.length}]:` + cols.map((c) => ` ${rcol(c)}`).join(""));
    for (const x of rows) lines.push("  " + cols.map((c) => rval(x[c])).join(" "));
    return lines.join("\n");
  }
  if (Array.isArray(data) && data.length && data.some((x) => (isObj(x) || Array.isArray(x)) && nonEmpty(x) && !isUnknownV(x))) {
    lines.push(`[${data.length}]:`);
    items(data, "  ");
    return lines.join("\n");
  }
  return "= " + rval(data);
}

function rparseValue(raw: string, n: number): Json {
  raw = pyStrip(raw);
  if (raw.startsWith("?")) {
    const rest = raw.slice(1);
    let details: Json;
    try {
      details = rest ? loads(rest) : {};
    } catch {
      throw err(`ligne ${n} : « ?{...} » attendu : ${JSON.stringify(raw.slice(0, 40))}`);
    }
    if (!isObj(details)) throw err(`ligne ${n} : details de l'inconnu : objet JSON attendu`);
    return { $unknown: details };
  }
  try {
    return loads(raw);
  } catch {
    throw err(`ligne ${n} : valeur JSON attendue : ${JSON.stringify(raw.slice(0, 60))}`);
  }
}

const RHEAD = new RegExp(`^("(?:[^"\\\\\\n]|\\\\[^\\n])*"|[^${WS}"\\[](?:[^"\\[\\n]*?[^${WS}"\\[])??)(?:\\[(\\d+)\\])?:((?: [^\\n]*)?)$`);

function rsplitKey(body: string, n: number): [string[], number | null, string] {
  const m = RHEAD.exec(body);
  if (!m) throw err(`ligne ${n} : « cle: valeur » attendu : ${JSON.stringify(body.slice(0, 50))}`);
  const raw = m[1];
  const p = raw.startsWith('"') ? [String(loads(raw))] : raw.split(">");
  if (!raw.startsWith('"') && p.some((x) => !x)) throw err(`ligne ${n} : chemin invalide : ${JSON.stringify(raw)}`);
  return [p, m[2] !== undefined ? Number(m[2]) : null, m[3]];
}

function merge(a: Json, b: Json, key: string, n: number): Json {
  if (isObj(a) && isObj(b) && !isUnknownV(a) && !isUnknownV(b)) {
    const out: Obj = { ...a };
    for (const [k, v] of Object.entries(b)) put(out, k, has(out, k) ? merge(out[k], v, k, n) : v);
    return out;
  }
  throw err(`ligne ${n} : cle en double ${JSON.stringify(key)}`);
}

function isJsonScalar(body: string): boolean {
  try {
    loads(body);
    return true;
  } catch {
    return body.startsWith("?");
  }
}

function rowValues(row: string, n: number): Json[] {
  const vals: Json[] = [];
  let i = 0;
  while (i < row.length) {
    while (i < row.length && row[i] === " ") i += 1;
    if (i >= row.length) break;
    if (row[i] === "?") {
      let j = i + 1;
      let details: Json = {};
      if (j < row.length && row[j] === "{") [details, j] = rawDecode(row, j);
      vals.push({ $unknown: details });
      i = j;
      continue;
    }
    let v: Json;
    try {
      [v, i] = rawDecode(row, i);
    } catch {
      throw err(`ligne ${n} : valeur JSON attendue : ${JSON.stringify(row.slice(i, i + 40))}`);
    }
    vals.push(v);
  }
  return vals;
}

function decodeRelationnel0(text: string): Json {
  const lines = text.split("\n");
  let pos = 0;
  const nest = (p: string[], value: Json): [string, Json] => {
    for (const k of p.slice(1).reverse()) {
      const o: Obj = {};
      put(o, k, value);
      value = o;
    }
    return [p[0], value];
  };
  const entry = (body: string, ind: number, n: number): [string, Json] => {
    const [p, count, rest] = rsplitKey(body, n);
    if (count !== null) {
      const colsText = pyStrip(rest);
      if (colsText) {
        const cols = rawTokens(colsText).map((t) => (t.startsWith('"') ? String(loads(t)) : t));
        const rows: Obj[] = [];
        for (let k = 0; k < count; k += 1) {
          if (pos >= lines.length || indentOf(lines[pos]) !== ind + 2) throw err(`ligne ${pos + 1} : ligne de table attendue`);
          const row = lines[pos].slice(ind + 2);
          pos += 1;
          const vals = rowValues(row, pos);
          if (vals.length !== cols.length) throw err(`ligne ${pos} : ${cols.length} valeurs attendues, ${vals.length} lues`);
          const r: Obj = {};
          cols.forEach((c, x) => put(r, c, vals[x]));
          rows.push(r);
        }
        return nest(p, rows);
      }
      const got = items(ind + 2);
      if (got.length !== count) throw err(`ligne ${n} : [${count}] annonce, ${got.length} element(s) ecrit(s)`);
      return nest(p, got);
    }
    if (pyStrip(rest)) return nest(p, rparseValue(rest, n));
    return nest(p, obj(ind + 2));
  };
  const obj = (ind: number, first: string | null = null): Obj => {
    const out: Obj = {};
    for (;;) {
      let body: string;
      let n: number;
      if (first !== null) {
        body = first;
        n = pos;
        first = null;
      } else {
        while (pos < lines.length && !pyStrip(lines[pos])) pos += 1;
        if (pos >= lines.length || indentOf(lines[pos]) < ind) break;
        if (indentOf(lines[pos]) > ind) throw err(`ligne ${pos + 1} : indentation inattendue`);
        body = lines[pos].slice(ind);
        if (body.startsWith("- ") || body === "-") break;
        pos += 1;
        n = pos;
      }
      const [key, value] = entry(body, ind, n);
      // Plusieurs chemins vers le meme objet (scripts>lint, puis scripts>test) se
      // FUSIONNENT ; une vraie contradiction (meme champ, deux valeurs) reste une erreur.
      put(out, key, has(out, key) ? merge(out[key], value, key, n) : value);
    }
    if (!Object.keys(out).length) throw err(`ligne ${pos + 1} : objet vide (ecrire {})`);
    return out;
  };
  const items = (ind: number): Json[] => {
    const out: Json[] = [];
    while (pos < lines.length && pyStrip(lines[pos]) && indentOf(lines[pos]) === ind && lines[pos].slice(ind).startsWith("- ")) {
      const body = lines[pos].slice(ind + 2);
      pos += 1;
      const n = pos;
      if (RHEAD.test(body) && !body.startsWith("{") && !body.startsWith("[") && !isJsonScalar(body)) out.push(obj(ind + 2, body));
      else out.push(rparseValue(body, n));
    }
    return out;
  };
  if (text.startsWith("= ")) return rparseValue(text.slice(2), 1);
  let result: Json;
  if (/^\[(\d+)\]:([^\n]*)$/.test(lines[0])) {
    pos = 1;
    result = entry("_root" + lines[0], 0, 1)[1];
  } else {
    result = obj(0);
  }
  if (lines.slice(pos).some((ln) => pyStrip(ln))) throw err(`ligne ${pos + 1} : texte en trop`);
  return result;
}

// ------------------------------------------------------------ registre

export const encodeSerie = guarded(encodeSerie0);
export const decodeSerie = guarded(decodeSerie0);
export const encodeGraphe = guarded(encodeGraphe0);
export const decodeGraphe = guarded(decodeGraphe0);
export const encodeConversation = guarded(encodeConversation0);
export const decodeConversation = guarded(decodeConversation0);
export const encodeAppels = guarded(encodeAppels0);
export const decodeAppels = guarded(decodeAppels0);
export const encodeMatrice = guarded(encodeMatrice0);
export const decodeMatrice = guarded(decodeMatrice0);
export const encodeMixte = guarded(encodeMixte0);
export const decodeMixte = guarded(decodeMixte0);
export const encodeChangements = guarded(encodeChangements0);
export const decodeChangements = guarded(decodeChangements0);
export const encodeRelationnel = guarded(encodeRelationnel0);
export const decodeRelationnel = guarded(decodeRelationnel0);

export type Forme = "serie" | "graphe" | "conversation" | "appels" | "matrice" | "mixte" | "changements" | "relationnel";
export const FORMES: Forme[] = ["serie", "graphe", "conversation", "appels", "matrice", "mixte", "changements", "relationnel"];

export const ENCODERS: Record<Forme, (data: Json) => string> = {
  serie: encodeSerie, graphe: encodeGraphe, conversation: encodeConversation, appels: encodeAppels,
  matrice: encodeMatrice, mixte: encodeMixte, changements: encodeChangements, relationnel: encodeRelationnel,
};
export const DECODERS: Record<Forme, (text: string) => Json> = {
  serie: decodeSerie, graphe: decodeGraphe, conversation: decodeConversation, appels: decodeAppels,
  matrice: decodeMatrice, mixte: decodeMixte, changements: decodeChangements, relationnel: decodeRelationnel,
};
