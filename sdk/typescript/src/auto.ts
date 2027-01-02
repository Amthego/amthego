// AMTHE polymorphe (2026-12-21) : portage exact de choose_format,
// encode_auto et decode_auto (sdk/python/amthe_compact.py), avec les formes
// qui manquaient encore au SDK TypeScript :
//   complet    RELATION [type=..., ...]          le format filaire du serveur
//   arbre_ids  liste[N]#^: avec ids de parents    documents (ancienne forme)
//   objets     cle: valeur, indente, sans JSON    donnees irregulieres
//   strict     cle: valeur, valeurs JSON          la forme que les modeles ecrivent
// Le AMTHE polymorphe essaie toutes les formes capables de representer les
// donnees, garde celles qui se relisent a l'identique et prend la moins
// chere en tokens (ou la plus fiable mesuree quand un modele lit ou ecrit).
// Le texte commence par « #amthe <forme> ».
//
// Meme texte, meme lecture que Python : verifie par test/auto_vectors.json
// (scripts/make_auto_vectors.py). Limites : celles de l'arbre indente et des
// formes specialisees (nombres ecrits comme JavaScript les ecrit, 1 et 1.0
// confondus, cles entieres dans l'ordre de JavaScript).
import type { Json } from "./tree.js";
import { CompactError, encode, encodeSymbols, decode } from "./compact.js";
import { put, own } from "./own.js";
import {
  cell, cellIn, encodeTreeIndented, decodeTreeIndented, inline, isUnknown, parseInline, rawTokens, scalarOut, split,
  TreeIndentedError, unknown, UNKNOWN,
} from "./tree_indented.js";
import { decodeTreeV2, encodeTreeV2 } from "./tree_v2.js";
import { DECODERS as FORME_DECODERS, ENCODERS as FORME_ENCODERS, FORMES, J, loads, pyEq, pyStrip, WS } from "./formes.js";

type Obj = { [k: string]: Json };

const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const err = (m: string) => new CompactError(m);
const SPACE = new RegExp(`[${WS}]`);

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

/** str.splitlines() de Python. */
function splitlines(s: string): string[] {
  const out = s.split(/\r\n|[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]/);
  if (out.length && out[out.length - 1] === "") out.pop();
  return out;
}

/** str(v) de Python, pour les valeurs d'une lecture. */
function pyStr(v: Json): string {
  if (v === null) return "None";
  if (v === true) return "True";
  if (v === false) return "False";
  if (typeof v === "string") return v;
  if (typeof v === "number") return String(v);
  return J(v);
}

function quote(text: string): string {
  return '"' + text.replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
}

// ------------------------------------------------------------ complet

function quoteIfNeeded(value: string): string {
  if (value.includes(",") || value.includes("]")) return '"' + value.replace(/"/g, '\\"') + '"';
  return value;
}

/** Relations -> blocs « RELATION [cle=valeur, ...] », le format filaire du serveur. */
export function encodeFull(rels: Json): string {
  if (!Array.isArray(rels)) throw err("complet : liste de relations attendue");
  const out: string[] = [];
  for (const r of rels) {
    if (!isObj(r)) throw err("complet : chaque relation est un objet");
    const parts: string[] = [];
    for (const [k, v] of Object.entries(r)) {
      if (v === null) continue;
      if (typeof v !== "string") throw err(`complet : valeur texte attendue pour ${JSON.stringify(k)}`);
      parts.push(`${k}=${quoteIfNeeded(v)}`);
    }
    out.push(`RELATION [${parts.join(", ")}]\n`);
  }
  return out.join("").replace(/\n+$/, "");
}

const BLOCK_RE = /^([A-Z_][A-Za-z0-9_]*)[\s]*\[([^\n]*)\][\s]*$/;
const RELATION_BLOCKS = new Set(["RELATION", "VERIFICATION", "EMERGENCE_REPORT", "SEMANTIC_WARNING", "POLICY_RULE",
  "POLICY_IGNORED", "APPROVAL", "AGENT", "SIMULATION", "APPROVER", "PAIR", "VOTE", "CONFIRM"]);

function splitTopLevel(value: string): string[] {
  const parts: string[] = [];
  let cur = "";
  let inQuotes = false;
  for (const c of value) {
    if (c === '"') {
      inQuotes = !inQuotes;
      cur += c;
    } else if (c === "," && !inQuotes) {
      parts.push(pyStrip(cur));
      cur = "";
    } else {
      cur += c;
    }
  }
  if (cur) parts.push(pyStrip(cur));
  return parts.filter((p) => p);
}

function parseKvBlock(inner: string): Record<string, string> {
  const kv: Record<string, string> = {};
  for (const part of splitTopLevel(inner)) {
    const at = part.indexOf("=");
    if (at < 0) continue;
    const key = pyStrip(part.slice(0, at));
    let val = pyStrip(part.slice(at + 1));
    if (val.length >= 2 && val[0] === '"' && val[val.length - 1] === '"') val = val.slice(1, -1);
    put(kv, key, val);
  }
  return kv;
}

/** Inverse de encodeFull : les relations d'un texte au format filaire. */
export function decodeFull(text: string): Record<string, string>[] {
  const rels: Record<string, string>[] = [];
  for (let line of splitlines(text)) {
    line = pyStrip(line);
    if (!line || line.startsWith("#!") || line === "---END---") continue;
    const m = BLOCK_RE.exec(line);
    if (!m || !RELATION_BLOCKS.has(m[1])) continue;
    const kv = parseKvBlock(m[2]);
    const r: Record<string, string> = {};
    for (const [k, v] of Object.entries(kv)) if (k !== "block") put(r, k, v);
    rels.push(r);
  }
  return rels;
}

// ------------------------------------------------------------ arbre_ids

const TREE_HEAD = new RegExp(`^([A-Za-z_][A-Za-z0-9_.]*)\\[(\\d+)\\](#?)(\\^?):((?:[${WS}]+[^${WS}]+)*)[${WS}]*$`);
const NUMLIKE = /^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/;

function treeCell(v: Json): string {
  if (v === null) return "null";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") {
    if (!Number.isFinite(v)) throw err(`nombre non representable en JSON : ${v}`);
    return String(v);
  }
  if (Array.isArray(v) || isObj(v)) return quote(J(v)) + "~";
  const s = v;
  if (["", "-", "null", "true", "false"].includes(s) || NUMLIKE.test(s) || new RegExp(`[${WS}"#]`).test(s) || s.endsWith("~")) {
    return quote(s);
  }
  return s;
}

function treeValue([text, quoted]: [string, boolean]): Json {
  if (quoted) return text;
  if (text.endsWith("~") && text.length > 1) {
    try {
      return loads(text.slice(0, -1));
    } catch {
      throw err(`valeur JSON illisible : ${JSON.stringify(text)}`);
    }
  }
  if (text === "null") return null;
  if (text === "true" || text === "false") return text === "true";
  if (NUMLIKE.test(text)) {
    if (/^[+-]?0\d/.test(text)) return text;
    if (text[0] === "+") throw err(`nombre illisible : ${JSON.stringify(text)}`);
    return Number(text);
  }
  return text;
}

function childLists(o: Obj): [string, Obj[]][] {
  return Object.entries(o).filter(([, v]) => Array.isArray(v) && v.length > 0 && v.every(isObj)) as [string, Obj[]][];
}

/** Arbre {liste: [objets...]} -> sections « liste[N]#^: colonnes » (forme arbre_ids). */
export function encodeTree(data: Json): string {
  if (!isObj(data) || !Object.values(data).every(Array.isArray)) throw err("encodeTree attend {nom: [objets]} a la racine");
  const order: string[] = [];
  const ownId = new Map<string, boolean>();
  const nested = new Map<string, boolean>();
  const cols = new Map<string, string[]>();
  const shape = (key: string, objs: Json[], isNested: boolean): void => {
    if (!ownId.has(key)) {
      order.push(key);
      ownId.set(key, true);
      nested.set(key, false);
      cols.set(key, []);
    }
    nested.set(key, nested.get(key)! || isNested);
    for (const o of objs) {
      if (!isObj(o)) throw err(`${key} : une liste d'objets est attendue`);
      const id = own(o, "id");
      if (!(typeof id === "string" && id && !id.includes("."))) ownId.set(key, false);
      const kids = new Set(childLists(o).map(([k]) => k));
      const c = cols.get(key)!;
      for (const k of Object.keys(o)) if (!kids.has(k) && !c.includes(k)) c.push(k);
      for (const [k, v] of childLists(o)) shape(k, v, true);
    }
  };
  for (const [key, objs] of Object.entries(data)) shape(key, objs as Json[], false);
  const rows = new Map<string, [Obj, string | null][]>(order.map((k) => [k, []]));
  const assign = (key: string, objs: Obj[], parent: string | null): void => {
    objs.forEach((o, i) => {
      const oid = ownId.get(key) ? (o.id as string) : parent !== null ? `${parent}.${i}` : String(i);
      rows.get(key)!.push([o, parent]);
      for (const [k, v] of childLists(o)) assign(k, v, oid);
    });
  };
  for (const [key, objs] of Object.entries(data)) assign(key, objs as Obj[], null);
  const lines: string[] = [];
  for (const key of order) {
    const isOwn = ownId.get(key)!;
    const isNested = nested.get(key)!;
    const c = cols.get(key)!.filter((x) => !(isOwn && x === "id"));
    const rs = rows.get(key)!;
    lines.push(`${key}[${rs.length}]${isOwn ? "#" : ""}${isNested ? "^" : ""}:` + c.map((x) => ` ${x}`).join(""));
    for (const [o, parent] of rs) {
      const cells = [...(isOwn ? [treeCell(o.id)] : []), ...(isNested ? [parent !== null ? treeCell(parent) : '""'] : [])];
      lines.push("  " + [...cells, ...c.map((x) => (Object.prototype.hasOwnProperty.call(o, x) ? treeCell(o[x]) : "-"))].join(" "));
    }
  }
  return lines.join("\n");
}

/** Inverse de encodeTree. Leve CompactError si une ligne, un nombre de lignes ou un parent ne colle pas. */
function decodeTree0(text: string): Json {
  type Sec = { key: string; n: number; own: boolean; nested: boolean; cols: string[]; rows: [number, [string, boolean][]][] };
  const sections: Sec[] = [];
  let cur: Sec | null = null;
  splitlines(text).forEach((line, idx) => {
    const n = idx + 1;
    if (!pyStrip(line)) return;
    if (!SPACE.test(line.slice(0, 1))) {
      const m = TREE_HEAD.exec(pyStrip(line));
      if (!m) throw err(`line ${n}: section header expected: ${JSON.stringify(line)}`);
      cur = { key: m[1], n: Number(m[2]), own: !!m[3], nested: !!m[4], cols: m[5].split(new RegExp(`[${WS}]+`)).filter((x) => x), rows: [] };
      sections.push(cur);
      return;
    }
    if (cur === null) throw err(`line ${n}: data line outside a section`);
    (cur as Sec).rows.push([n, split(line)]);
  });
  const nodes = new Map<string, Obj>();
  const links: [string, Obj, string | null, number][] = [];
  const root: Obj = {};
  for (const sec of sections) {
    if (sec.rows.length !== sec.n) throw err(`${sec.key}[${sec.n}] announced, ${sec.rows.length} line(s) written`);
    const width = sec.cols.length + (sec.own ? 1 : 0) + (sec.nested ? 1 : 0);
    const pos = new Map<string | null, number>();
    for (const [n, words] of sec.rows) {
      if (words.length !== width) throw err(`line ${n}: ${sec.key} expects ${width} values, ${words.length} read`);
      let i = 0;
      const obj: Obj = {};
      let parent: string | null = null;
      if (sec.own) {
        obj.id = treeValue(words[0]);
        i = 1;
      }
      if (sec.nested) {
        parent = !(words[i][0] === "" && words[i][1]) ? pyStr(treeValue(words[i])) : null;
        i += 1;
      }
      sec.cols.forEach((c, k) => {
        const w = words[i + k];
        if (!(w[0] === "-" && !w[1])) put(obj, c, treeValue(w));
      });
      const k = pos.get(parent) ?? 0;
      pos.set(parent, k + 1);
      const oid = sec.own ? pyStr(obj.id) : parent !== null ? `${parent}.${k}` : String(k);
      if (nodes.has(oid)) throw err(`line ${n}: duplicate id ${JSON.stringify(oid)}`);
      nodes.set(oid, obj);
      links.push([sec.key, obj, parent, n]);
    }
  }
  const append = (o: Obj, key: string, obj: Obj): void => {
    const cur = own(o, key);
    if (cur === undefined) put(o, key, [obj]);
    else if (Array.isArray(cur)) cur.push(obj);
    else throw err(`${key} : une liste est attendue`);
  };
  for (const [key, obj, parent, n] of links) {
    if (parent === null) append(root, key, obj);
    else if (nodes.has(parent)) append(nodes.get(parent)!, key, obj);
    else throw err(`line ${n}: unknown parent ${JSON.stringify(parent)}`);
  }
  return root;
}

export const decodeTree = guarded(decodeTree0);

// ------------------------------------------------------------ objets / strict

/** Cle de la forme objets : entre guillemets seulement si elle pourrait se lire autrement. */
function okey(k: string): string {
  if (!k || k.includes(": ") || k.includes("\n") || k.includes("\r") || k.endsWith(":") || "-\"?= \t".includes(k[0])
      || " \t".includes(k[k.length - 1]) || k.includes("#")) {
    return JSON.stringify(k);
  }
  return k;
}

function osimple(v: Json): string | null {
  if (isObj(v)) return Object.keys(v).length === 0 ? "{}" : isUnknown(v) ? inline(v) : null;
  if (Array.isArray(v)) {
    if (!v.length) return "[]";
    return v.every((x) => scalarOut(x) !== null || typeof x === "string") ? inline(v) : null;
  }
  return null;
}

function encodeObjects0(data: Json, jsonValues = false): string {
  const lines: string[] = [];
  const dumps = (v: Json): string => {
    if (isUnknown(v)) {
      const d = (v as Obj)[UNKNOWN] as Obj;
      return "?" + (Object.keys(d).length ? J(d) : "");
    }
    return J(v);
  };
  const scalarCell = (v: Json, ind: string): [string, string[]] => {
    if (jsonValues) return [dumps(v), []];
    const blocks: string[][] = [];
    const c = cell(v, blocks);
    return [c, blocks.flatMap((part) => part.map((t) => ind + "  " + (t ? "| " + t : "|")))];
  };
  const simpleOf = (v: Json): string | null => {
    if (jsonValues) {
      if (isObj(v) && Object.keys(v).length && !isUnknown(v)) return null;
      if (Array.isArray(v) && v.length && !v.every((x) => !(isObj(x) || Array.isArray(x)))) return null;
      return isObj(v) || Array.isArray(v) ? dumps(v) : null;
    }
    return osimple(v);
  };
  const field = (k: string, v: Json, ind: string): void => {
    const simple = simpleOf(v);
    if (simple !== null) {
      lines.push(`${ind}${okey(k)}: ${simple}`);
    } else if (isObj(v)) {
      lines.push(`${ind}${okey(k)}:`);
      obj(v, ind + "  ");
    } else if (Array.isArray(v)) {
      lines.push(`${ind}${okey(k)}:`);
      items(v, ind + "  ");
    } else {
      const [c, extra] = scalarCell(v, ind);
      lines.push(`${ind}${okey(k)}: ${c}`);
      lines.push(...extra);
    }
  };
  const obj = (o: Obj, ind: string): void => {
    for (const [k, v] of Object.entries(o)) field(k, v, ind);
  };
  const items = (seq: Json[], ind: string): void => {
    for (const x of seq) {
      if (isObj(x) && Object.keys(x).length && !isUnknown(x)) {
        let first = true;
        for (const [k, v] of Object.entries(x)) {
          if (first) {
            const before = lines.length;
            field(k, v, ind + "  ");
            lines[before] = ind + "- " + lines[before].slice(ind.length + 2);
            first = false;
          } else {
            field(k, v, ind + "  ");
          }
        }
      } else if (Array.isArray(x) && x.length && simpleOf(x) === null) {
        lines.push(`${ind}-`);
        items(x, ind + "  ");
      } else {
        const simple = isObj(x) || Array.isArray(x) ? simpleOf(x) : null;
        if (simple !== null) {
          lines.push(`${ind}- ${simple}`);
        } else {
          const [c, extra] = scalarCell(x, ind);
          lines.push(`${ind}- ${c}`);
          lines.push(...extra);
        }
      }
    }
  };
  if (isObj(data) && Object.keys(data).length && !(jsonValues && isUnknown(data))) {
    obj(data, "");
  } else if (Array.isArray(data) && data.length && simpleOf(data) === null) {
    items(data, "");
  } else {
    const simple = isObj(data) || Array.isArray(data) ? simpleOf(data) : null;
    return "= " + (simple !== null ? simple : jsonValues ? dumps(data) : inline(data));
  }
  return lines.join("\n");
}

const IBLOCK = /^\|(\d+)$/;
const KEY_SEP = /^([^\n]*?):(?: |$)/;
const QUOTED_FIELD = /^"(?:[^"\\]|\\[^\n])*":/;
const BARE_FIELD = /^[^ ][^\n]*?:(?: |$)/;

function decodeObjects0(text: string, jsonValues = false): Json {
  const lines = text.split("\n");
  let pos = 0;
  const indent = (ln: string): number => ln.length - ln.replace(/^ +/, "").length;
  const lstrip = (ln: string): string => ln.replace(/^ +/, "");

  const valueOf = (raw0: string, n: number): Json => {
    let raw = pyStrip(raw0);
    if (raw && "[{".includes(raw[0]) && !jsonValues) raw = rawTokens(raw).join("");
    if (jsonValues) {
      if (raw.startsWith("?")) {
        let details: Json;
        try {
          details = pyStrip(raw.slice(1)) ? loads(raw.slice(1)) : {};
        } catch (e) {
          throw err(`line ${n}: unreadable unknown value: ${JSON.stringify(raw.slice(0, 60))} (${(e as Error).message})`);
        }
        if (!isObj(details)) throw err(`line ${n}: details of an unknown value: JSON object expected`);
        return unknown(details);
      }
      if (!IBLOCK.test(raw)) {
        try {
          return loads(raw);
        } catch (e) {
          throw err(`line ${n}: JSON value expected: ${JSON.stringify(raw.slice(0, 60))} (${(e as Error).message})`);
        }
      }
    }
    if (raw && !"\"[{?|".includes(raw[0]) && rawTokens(raw).length > 1) return raw;
    const [val, blk] = raw ? cellIn(raw) : (["", null] as [Json, null]);
    if (blk === null) return val;
    const part: string[] = [];
    for (let b = 0; b < blk; b += 1) {
      if (pos >= lines.length) throw err(`line ${n}: incomplete '|' block`);
      const body = lstrip(lines[pos]);
      if (body === "|") part.push("");
      else if (body.startsWith("| ")) part.push(body.slice(2));
      else throw err(`line ${pos + 1}: '|' block line expected`);
      pos += 1;
    }
    return part.join("\n");
  };

  const splitKey = (body: string, n: number): [string, string] => {
    if (body.startsWith('"')) {
      const [key, j] = parseInline(body);
      if (typeof key !== "string" || body.slice(j, j + 1) !== ":") throw err(`line ${n}: 'key: value' expected`);
      return [key, body.slice(j + 1)];
    }
    const m = KEY_SEP.exec(body);
    if (!m || !m[1] || "-\"?= \t".includes(m[1][0])) throw err(`line ${n}: 'key: value' expected: ${JSON.stringify(body)}`);
    return [m[1], body.slice(m[0].length)];
  };

  const skipBlank = (): void => {
    while (pos < lines.length && !pyStrip(lines[pos])) pos += 1;
  };

  const block = (ind: number): Json => {
    skipBlank();
    if (pos >= lines.length || indent(lines[pos]) !== ind) throw err(`line ${pos + 1}: block indented by ${ind} spaces expected`);
    return lstrip(lines[pos]).startsWith("-") ? items(ind) : obj(ind);
  };

  const obj = (ind: number, firstBody: string | null = null): Obj => {
    const out: Obj = {};
    for (;;) {
      let body: string;
      let n: number;
      if (firstBody !== null) {
        body = firstBody;
        n = pos;
        firstBody = null;
      } else {
        skipBlank();
        if (pos >= lines.length || indent(lines[pos]) < ind) return out;
        if (indent(lines[pos]) > ind) throw err(`line ${pos + 1}: unexpected indentation`);
        body = lines[pos].slice(ind);
        if (body.startsWith("-")) return out;
        pos += 1;
        n = pos;
      }
      const [key, rest] = splitKey(body, n);
      if (own(out, key) !== undefined) throw err(`line ${n}: duplicate key ${JSON.stringify(key)}`);
      put(out, key, pyStrip(rest) ? valueOf(rest, n) : block(ind + 2));
    }
  };

  const items = (ind: number): Json[] => {
    const out: Json[] = [];
    for (;;) {
      skipBlank();
      if (pos >= lines.length || indent(lines[pos]) !== ind || !lines[pos].slice(ind).startsWith("-")) {
        if (pos < lines.length && pyStrip(lines[pos]) && indent(lines[pos]) > ind) throw err(`line ${pos + 1}: unexpected indentation`);
        return out;
      }
      let body = lines[pos].slice(ind + 1);
      pos += 1;
      const n = pos;
      if (!pyStrip(body)) {
        out.push(block(ind + 2));
      } else if (!body.startsWith(" ")) {
        throw err(`line ${n}: '-' followed by a space expected`);
      } else {
        body = body.slice(1);
        const looksField = body.startsWith('"') ? QUOTED_FIELD.test(body) : !"\"[{?".includes(body[0]) && BARE_FIELD.test(body);
        out.push(looksField ? obj(ind + 2, body) : valueOf(body, n));
      }
    }
  };

  const textBody = text.replace(/^\n+|\n+$/g, "");
  if (textBody.startsWith("= ")) {
    if (jsonValues) return valueOf(textBody.slice(2), 1);
    return parseInline(pyStrip(textBody.slice(2)))[0];
  }
  if (!pyStrip(textBody)) return {};
  const result = lstrip(textBody).startsWith("-") ? items(0) : obj(0);
  skipBlank();
  if (pos < lines.length) throw err(`line ${pos + 1}: extra text`);
  return result;
}

/** Document JSON -> forme « objets » (cle: valeur, indente). Sans perte (decodeObjects). */
export const encodeObjects = guarded((data: Json): string => encodeObjects0(data, false));
/** Inverse de encodeObjects. */
export const decodeObjects = guarded((text: string): Json => decodeObjects0(text, false));
/** Forme « strict » : la structure de « objets », chaque valeur ecrite en JSON. */
export const encodeStrict = guarded((data: Json): string => encodeObjects0(data, true));
/** Inverse de encodeStrict (lit aussi l'ancien nom « objets_json »). */
export const decodeStrict = guarded((text: string): Json => decodeObjects0(text, true));

// ------------------------------------------------------------ choix de la forme

const TOKEN_RE = new RegExp(` ?[A-Za-z]+| ?\\p{Nd}{1,3}|[^${WS}A-Za-z\\p{Nd}]+|[${WS}]+`, "gu");

/** Estimation des tokens d'un texte, proche des tokenizers BPE (la meme qu'en Python). */
export function estimateTokens(text: string): number {
  return (text.match(TOKEN_RE) ?? []).length;
}

export const FORMS_RELATIONS = ["complet", "lignes", "tableau", "symboles"] as const;
export const FORMS_DOCUMENT = ["arbre", "arbre_n", "arbre_ids", "objets", "strict", ...FORMES] as const;
/** « arbre2 » (l'arbre v2) n'est choisie que si `forms` la demande : un lecteur 0.2.19 ou plus ancien ne la connait pas. */
export type Form = (typeof FORMS_RELATIONS)[number] | (typeof FORMS_DOCUMENT)[number] | "arbre2";
export type Task = "lire" | "ecrire";

/** Fiabilite mesuree (reussites, essais) de chaque forme quand un modele lit ou ecrit : voir docs/BENCHMARK_AMTHE.md. */
export const RELIABILITY: Record<string, Partial<Record<Form, [number, number]>>> = {
  "relations/lire": { lignes: [26, 48], symboles: [25, 48], complet: [22, 48], tableau: [18, 48] },
  "relations/ecrire": { complet: [24, 48], symboles: [21, 48], lignes: [17, 48], tableau: [15, 48] },
  "tabulaire/lire": { arbre_n: [108, 144], arbre: [99, 144], arbre_ids: [85, 144] },
  "tabulaire/ecrire": { arbre_n: [107, 120], arbre: [80, 120] },
  "irregulier/ecrire": { strict: [48, 48], relationnel: [40, 48], mixte: [37, 48], objets: [29, 48], arbre_n: [25, 48] },
  "irregulier/lire": { arbre: [519, 525], arbre_n: [517, 525] },
};

const asRels = (d: Json) => d as unknown as Record<string, unknown>[];

const ENCODE: Record<Form, (d: Json) => string> = {
  complet: encodeFull,
  lignes: (d) => encode(asRels(d)),
  tableau: (d) => encode(asRels(d), { table: true }),
  symboles: (d) => encodeSymbols(asRels(d)),
  arbre: guarded((d: Json) => encodeTreeIndented(d)),
  arbre_n: guarded((d: Json) => encodeTreeIndented(d, { counts: "line" })),
  arbre_ids: encodeTree,
  objets: encodeObjects,
  strict: encodeStrict,
  ...FORME_ENCODERS,
  arbre2: guarded((d: Json) => encodeTreeV2(d)),
};

const DECODE: Record<string, (t: string) => Json> = {
  complet: (t) => decodeFull(t) as unknown as Json,
  lignes: (t) => decode(t) as unknown as Json,
  tableau: (t) => decode(t) as unknown as Json,
  symboles: (t) => decode(t) as unknown as Json,
  arbre: guarded((t: string) => decodeTreeIndented(t)),
  arbre_n: guarded((t: string) => decodeTreeIndented(t)),
  arbre_ids: decodeTree,
  objets: decodeObjects,
  strict: decodeStrict,
  objets_json: decodeStrict,
  ...FORME_DECODERS,
  arbre2: guarded((t: string) => decodeTreeV2(t)),
};

const ORDER = Object.keys(ENCODE) as Form[];

function isRelations(data: Json): boolean {
  return Array.isArray(data) && data.length > 0 && data.every((r) =>
    isObj(r) && ["type", "subject", "object"].every((k) => typeof own(r, k) === "string")
    && Object.values(r).every((v) => typeof v === "string"));
}

/** {forme: texte} pour chaque forme AMTHE qui represente ces donnees sans perte (relue a l'identique). */
export function candidates(data: Json, forms?: readonly Form[]): Partial<Record<Form, string>> {
  const pool = forms && forms.length ? forms : isRelations(data) ? [...FORMS_RELATIONS, ...FORMS_DOCUMENT] : FORMS_DOCUMENT;
  const out: Partial<Record<Form, string>> = {};
  for (const f of pool) {
    try {
      const text = ENCODE[f](data);
      if (pyEq(DECODE[f](text), data)) out[f] = text;
    } catch {
      // une forme qui ne sait pas representer ces donnees est ecartee
    }
  }
  return out;
}

/** Sorte de donnees : relations, une forme specialisee, tabulaire ou irregulier. */
export function dataKind(data: Json): string {
  if (isRelations(data)) return "relations";
  for (const form of ["changements", "appels", "conversation", "serie", "graphe", "matrice"] as Form[]) {
    try {
      if (pyEq(DECODE[form](ENCODE[form](data)), data)) return form;
    } catch {
      // pas cette forme
    }
  }
  let j: number;
  let t: number;
  try {
    j = estimateTokens(J(data));
    t = estimateTokens(encodeTreeIndented(data));
  } catch (e) {
    if (e instanceof CompactError || e instanceof TreeIndentedError) return "irregulier";
    throw e;
  }
  return j && (j - t) / j >= 0.25 ? "tabulaire" : "irregulier";
}

export interface FormatDetail {
  sorte: string;
  tache: Task | null;
  fiabilite: Partial<Record<Form, number>>;
  tokens: Partial<Record<Form, number>>;
}

/**
 * La forme AMTHE a utiliser pour ces donnees : [forme, texte, detail].
 * Sans tache (entre machines) : la moins chere en tokens. Avec « lire » ou
 * « ecrire » (un modele lit ou ecrit) : la plus fiable mesuree, et a 2 points
 * pres, la moins chere.
 */
export function chooseFormat(data: Json, task: Task | null = null, forms?: readonly Form[]): [Form, string, FormatDetail] {
  const kind = dataKind(data);
  const pool = forms ?? (kind === "relations" ? [...FORMS_RELATIONS, "arbre", "arbre_n"] as Form[] : FORMS_DOCUMENT);
  const cands = candidates(data, pool);
  const names = Object.keys(cands) as Form[];
  if (!names.length) throw err("no AMTHE form represents this data without loss");
  const costs: Partial<Record<Form, number>> = {};
  for (const f of names) costs[f] = estimateTokens(cands[f]!);
  const cheapest = (fs: Form[]) => fs.reduce((a, b) => (costs[b]! < costs[a]! || (costs[b] === costs[a] && ORDER.indexOf(b) < ORDER.indexOf(a)) ? b : a));
  if (task === null || task === undefined) {
    const best = cheapest(names);
    return [best, cands[best]!, { sorte: kind, tache: null, fiabilite: {}, tokens: costs }];
  }
  if (task !== "lire" && task !== "ecrire") throw err(`unknown task: ${JSON.stringify(task)} (read or write)`);
  const table = RELIABILITY[`${kind}/${task}`] ?? {};
  const rates: Partial<Record<Form, number>> = {};
  for (const f of names) {
    const c = table[f];
    if (c) rates[f] = c[1] ? c[0] / c[1] : 0;
  }
  const rated = Object.keys(rates) as Form[];
  let choice = names;
  if (rated.length) {
    const top = Math.max(...rated.map((f) => rates[f]!));
    choice = rated.filter((f) => rates[f]! >= top - 0.02);
  }
  const best = cheapest(choice);
  return [best, cands[best]!, { sorte: kind, tache: task, fiabilite: rates, tokens: costs }];
}

/** AMTHE polymorphe : la forme choisie par chooseFormat, precedee de « #amthe <forme> ». */
export function encodeAuto(data: Json, task: Task | null = null, forms?: readonly Form[]): string {
  const [form, text] = chooseFormat(data, task, forms);
  return `#amthe ${form}\n${text}`;
}

const HEADER = new RegExp(`^[${WS}]*#amthe ([\\p{L}\\p{N}_]+)\\n`, "u");

/**
 * Relit un texte ecrit par encodeAuto (« #amthe <forme> » en tete). Sans cette
 * ligne : arbre indente s'il commence par « @ », format complet s'il contient
 * « RELATION [ ».
 */
export function decodeAuto(text: string, opts: { lenient?: boolean; warnings?: string[] } = {}): Json {
  // Rien n'est retire apres l'en-tete : la fin du texte peut faire partie des donnees.
  const m = HEADER.exec(text);
  const body = m ? text.slice(m[0].length) : pyStrip(text);
  let form: string;
  if (m) form = m[1];
  else if (body.startsWith("@")) form = "arbre";
  else if (body.includes("RELATION [")) form = "complet";
  else throw err("unknown AMTHE form: '#amthe <form>' is missing");
  if (!Object.prototype.hasOwnProperty.call(DECODE, form)) throw err(`unknown AMTHE form: ${JSON.stringify(form)}`);
  if (form === "arbre" || form === "arbre_n" || form === "arbre2") {
    return guarded(decodeTreeIndented)(body, { lenient: opts.lenient, warnings: opts.warnings });
  }
  return DECODE[form](body);
}
