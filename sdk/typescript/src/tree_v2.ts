// Arbre v2 (2027-01-02) : portage exact de amthe_tree2 (SDK Python). Meme texte, meme lecture, memes refus, meme
// consigne : verifie par conformance/tree_v2/vectors.json. Regles du format : docs/AMTHE_ARBRE_V2_SPEC.md.
//
// Limites, connues et sans perte de valeur : les memes que l'arbre v1 (voir tree_indented.ts) : 1.0 s'ecrit « 1 », et
// une cle qui ressemble a un entier passe en premier.
import type { Json } from "./tree.js";
import { put } from "./own.js";
import { isUnknown, TreeIndentedError, UNKNOWN } from "./tree_indented.js";

export const TREE_V2_LEVELS = ["names", "columns", "max"] as const;
/** names : trois cases au plus, puis chaque champ nomme sur sa ligne, et une liste sur la ligne de son parent (petits modeles) ;
 *  columns : toutes les colonnes utiles, une table par liste fille (par defaut) ; max : plus les debuts et fins communs, le moins de tokens.
 *  Dans l'en-tete : les valeurs communes (sauf names) et les champs faits d'autres champs, url=https://x.io/{id}. */
export type TreeV2Level = (typeof TREE_V2_LEVELS)[number];
/** end : la derniere ligne @end (`encodeTreeV2(data) + "\n@end"`) est exigee ; aucune coupure ne peut alors perdre des
 *  donnees en silence. Elle peut redire des comptes, `@end orders=8 lines=21` : ils sont verifies. */
export type TreeV2Options = { lenient?: boolean; warnings?: string[]; maxExpanded?: number; end?: boolean };

type Obj = { [k: string]: Json };
const MISS = Symbol("-"); // champ absent
const KID = Symbol("liste fille"); // valeur ecrite sur les lignes du dessous
type Cell = Json | typeof MISS | typeof KID;

const MAX_EXPANDED = 50_000_000; // caracteres que les regles d'un texte peuvent produire
const MAX_REFS = 8; // renvois dans un modele
const MAX_DEPTH = 100; // niveaux d'imbrication
const FEW = 3; // cases d'une ligne au niveau « names »

const fail = (m: string): TreeIndentedError => new TreeIndentedError(m);
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const has = (o: object, k: string): boolean => Object.prototype.hasOwnProperty.call(o, k);
const show = (s: string): string => JSON.stringify(s.slice(0, 80));

// --- texte -----------------------------------------------------------------
const SP = " \t\r"; // separent les mots ; \n finit la ligne
// Espaces et controles : jamais nus.
const GAP = "\\x00-\\x20\\x7f-\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff";
const COST = / ?[A-Za-z]+| ?[0-9]{1,3}|[^ A-Za-z0-9]+| +/g;
const NUM = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?$/;
const NUMLIKE = /^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?$/;
const INT_KEY = /^(0|-?[1-9][0-9]{0,14})$/;
const COUNT = /^[0-9]{0,15}$/;
const WORDS = new Set(["", "-", ".", "?", "null", "true", "false"]);
const STOP = SP + '"[]{}^=,:>.'; // finit un nom nu
const BAD_NAME = new RegExp(`[${GAP}"\\[\\]{}^=,:>.]|^@`); // jamais nu dans un nom
const BAD_CELL = new RegExp(`[${GAP}"]|^[\\[{@]|[=?][\\[{]`); // jamais nu dans une case
const BAD_IN = new RegExp(`[${GAP}"\\[\\]{},]`); // jamais nu entre crochets
const BAD_RULE = new RegExp(`[${GAP}"]|^[\\[?]|\\{\\{|\\}\\}`); // jamais nu dans une regle
const NAMED = new RegExp(`^[^${GAP}"\\[\\]{}^=,:>]+=`); // « nom=... »

/** Nombre de tokens estime. */
const cost = (s: string): number => s.match(COST)?.length ?? 0;
const q = (s: string): string => JSON.stringify(s);
const nameOf = (k: string): string => (WORDS.has(k) || BAD_NAME.test(k) ? q(k) : k);
/** « a.b » : le chemin ecrit, qui sert aussi de cle dans les dictionnaires. */
const pathOf = (p: readonly string[]): string => p.map(nameOf).join(".");
/** Nom d'une table en tete de ligne. Entre guillemets s'il commence comme @end : un texte coupe la aurait l'air entier. */
const titleOf = (p: readonly string[]): string => pathOf(p).replace(/^end[^.]*/, '"$&"');

/** Longueur en caracteres Unicode, comme en Python. */
function size(s: string): number {
  return /[\ud800-\udbff]/.test(s) ? [...s].length : s.length;
}

/** Texte d'un nombre, d'un booleen ou de null ; null pour le reste. */
function plain(v: Json): string | null {
  return v === null || typeof v === "boolean" || typeof v === "number" ? JSON.stringify(v) : null;
}

/** Valeur entre crochets : [a b c], {nom=valeur nom2=valeur2}, ?{...}. */
function inline(v: Json): string {
  const out = plain(v);
  if (out !== null) return out;
  if (Array.isArray(v)) return "[" + v.map(inline).join(" ") + "]";
  if (isObj(v)) {
    let head = "";
    let o = v;
    if (isUnknown(v)) {
      head = "?";
      o = v[UNKNOWN] as Obj;
      if (!Object.keys(o).length) return head;
    }
    return head + "{" + Object.entries(o).map(([k, x]) => nameOf(k) + "=" + inline(x)).join(" ") + "}";
  }
  const s = v as string;
  return WORDS.has(s) || s[0] === "?" || NUMLIKE.test(s) || BAD_IN.test(s) ? q(s) : s;
}

/** Un texte peut-il etre une case sans guillemets ? */
const bare = (s: string, inside: boolean): boolean =>
  !(WORDS.has(s) || BAD_CELL.test(s) || NAMED.test(s) || (inside && BAD_IN.test(s)));

const cellOf = (v: Json, inside = false): string =>
  typeof v !== "string" ? inline(v) : bare(v, inside) && !NUMLIKE.test(v) ? v : q(v);

/** Case toujours lue comme du texte (cle, partie variable d'un texte) : 007 reste nu. */
const wordOf = (s: string, inside = false): string => (bare(s, inside) ? s : q(s));
const esc = (s: string): string => s.replace(/[{}]/g, "$&$&");

/** Texte d'une regle « nom=texte » : nu si possible. */
const ruleOf = (t: string): string => (WORDS.has(t) || BAD_RULE.test(t) || NUMLIKE.test(t) ? q(t) : t);

/** Texte d'une valeur citee par un modele : un texte, ou un nombre comme il est ecrit ; null pour le reste. */
const textOf = (v: Cell): string | null => (typeof v === "string" ? v : typeof v === "number" ? JSON.stringify(v) : null);

/** Valeur de {key} seul : un entier si la cle en est un, sinon la cle. */
const keyValue = (k: string): Json => (INT_KEY.test(k) ? Number(k) : k);

// --- forme des donnees -----------------------------------------------------
function deeper(depth: number): number {
  if (depth >= MAX_DEPTH) throw fail(`nested deeper than ${MAX_DEPTH} levels`);
  return depth + 1;
}

/** Refuse ce qui n'est pas du JSON, ou qui est trop imbrique. */
function check(v: Json, depth = 0): void {
  if (typeof v === "object" && v !== null) {
    deeper(depth);
    for (const x of Array.isArray(v) ? v : Object.values(v)) check(x, depth + 1);
  } else if (!(v === null || typeof v === "string" || typeof v === "boolean" || Number.isFinite(v))) {
    throw fail(`value JSON cannot represent: ${String(v)}`);
  }
}

const isRows = (v: Json): v is Obj[] => Array.isArray(v) && v.length > 0 && v.every((x) => isObj(x) && !isUnknown(x));
const isFilled = (v: Cell): v is Obj => isObj(v) && Object.keys(v).length > 0 && !isUnknown(v);

/** Les objets partagent-ils l'essentiel (70 %) de leurs champs ? */
function alike(objs: readonly Obj[]): boolean {
  const names = new Set<string>();
  let n = 0;
  for (const o of objs) {
    for (const k of Object.keys(o)) {
      names.add(k);
      n += 1;
    }
  }
  return 10 * n >= 7 * names.size * objs.length;
}

type Kind = "list" | "map" | "lists";

/** Ce qui s'ecrit en table : une liste d'objets, un objet d'objets semblables, ou un objet de listes d'objets semblables. */
function kindOf(v: Json): Kind | null {
  if (isRows(v)) return "list";
  if (!isFilled(v)) return null;
  const vals = Object.values(v);
  if (vals.length > 2 && vals.every(isFilled) && alike(vals)) return "map";
  if (vals.length > 1 && vals.every(isRows)) {
    const flat = vals.flat();
    if (flat.every(isFilled) && flat.length < vals.length * new Set(flat.flatMap((o) => Object.keys(o))).size && alike(flat)) {
      return "lists";
    }
  }
  return null;
}

/** Egalite JSON. */
function same(a: Cell | undefined, b: Cell | undefined): boolean {
  if (a === b) return true;
  if (Array.isArray(a)) return Array.isArray(b) && a.length === b.length && a.every((x, i) => same(x, b[i]));
  if (!isObj(a) || !isObj(b)) return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every((k) => has(b, k) && same(a[k], b[k]));
}

// --- tables ----------------------------------------------------------------
/** rows : objets ; keys : leurs cles (null dans une liste) ; ups : numeros de leurs lignes parentes ; parents : tables
 *  parentes (null : la racine) ; count : nombre de cles. */
class Table {
  rows: Obj[] = [];
  keys: (string | null)[] = [];
  ups: number[] = [];
  parents: (Table | null)[] = [];
  kids: Table[] = [];
  count = 0;
  cols = new Map<string, Col>();
  solid: Col[] = [];
  refs: Ref[] = [];
  whole = false; // chaque ligne dit tout, rien dans l'en-tete
  constructor(readonly path: string[], readonly kind: Kind) {}
}
type Tables = Map<string, Table>;
type Placed = [depth: number, table: Table, row: number, parent: Table | null];

/** Listes filles d'un objet, dans l'ordre de ses champs. */
function* kidsOf(o: Obj, path: string[] = []): Generator<[string[], Json, Kind]> {
  for (const [k, v] of Object.entries(o)) {
    if (typeof v !== "object" || v === null) continue;
    const kind = kindOf(v);
    if (kind) yield [[...path, k], v, kind];
    else if (isFilled(v)) yield* kidsOf(v, [...path, k]);
  }
}

/** Tables d'une section, et toutes ses lignes dans l'ordre. Au niveau « names », pas de table fille : un petit modele lit
 *  mieux une liste ecrite dans la ligne de son parent, et cette ligne dit alors tout (docs/BENCHMARK_ARBRE_V2.md). */
function gather(root: string[], value: Json, rootKind: Kind, level: number): [Tables, Placed[]] {
  const tabs: Tables = new Map();
  const order: Placed[] = [];
  const add = (path: string[], v: Json, kind: Kind, up: Table | null, at: number, depth: number): void => {
    const id = pathOf(path);
    let t = tabs.get(id);
    if (!t) tabs.set(id, (t = new Table(path, kind)));
    if (t.kind !== kind) return; // reste en ligne dans son parent
    if (!t.parents.includes(up)) {
      t.parents.push(up);
      up?.kids.push(t);
    }
    const items: [string | null, Obj][] =
      kind === "list" ? (v as Obj[]).map((o) => [null, o])
        : kind === "map" ? (Object.entries(v as Obj) as [string, Obj][])
          : Object.entries(v as { [k: string]: Obj[] }).flatMap(([k, x]) => x.map((o): [string, Obj] => [k, o]));
    t.count += Array.isArray(v) ? v.length : Object.keys(v as Obj).length;
    for (const [key, o] of items) {
      const i = t.rows.length;
      t.rows.push(o);
      t.keys.push(key);
      t.ups.push(at);
      order.push([depth, t, i, up]);
      for (const [p, x, k] of kidsOf(o)) {
        if (level) add(p, x, k, t, i, depth + 1);
        else t.whole = true;
      }
    }
  };
  add(root, value, rootKind, null, 0, 0);
  return [tabs, order];
}

/** Valeur sans ses listes filles ; MISS pour un objet qui n'avait qu'elles. */
function strip(v: Json, path: string[], tabs: Tables): Cell {
  if (typeof v !== "object" || v === null) return v;
  const kind = kindOf(v);
  if (kind) return tabs.get(pathOf(path))?.kind === kind ? KID : v;
  if (!isFilled(v)) return v;
  const out: Obj = {};
  for (const [k, x] of Object.entries(v)) {
    const y = strip(x, [...path, k], tabs);
    if (y !== KID && y !== MISS) put(out, k, y as Json);
  }
  return Object.keys(out).length ? out : MISS;
}

// --- colonnes --------------------------------------------------------------
/** Un champ d'une table. vals : valeurs par ligne ; alive : les lignes ou son objet existe ; cells : texte de sa case.
 *  Un objet mis en colonnes a ses champs dans kids. mode :
 *    opt   nom=valeur, sur la ligne           def   valeur commune, dans l'en-tete
 *    pos   une case                           tpl   modele fait d'autres valeurs, dans l'en-tete
 *    part  une case, partie variable d'un texte dont le debut et la fin sont dans l'en-tete
 *    in    dans un objet ecrit en ligne */
class Col {
  cells = new Map<number, string>();
  kids: Map<string, Col> | null = null;
  solid: Col[] = [];
  mode: "opt" | "pos" | "part" | "def" | "tpl" | "in" = "opt";
  rule: string | null = null;
  want = new Map<number, Json>();
  price = 0;
  cited = false;
  readonly name: string;
  constructor(readonly path: string[], readonly alive: Map<number, Obj>, public vals: Map<number, Cell>) {
    this.name = nameOf(path[path.length - 1]);
  }
  get inside(): boolean {
    return this.path.length > 1;
  }
}

/** Champs d'une serie d'objets. Un objet present dans au moins la moitie des lignes, avec presque toujours les memes
 *  champs, est mis en colonnes. */
function fields(objs: Map<number, Obj>, path: string[], tabs: Tables, flat: Col[]): Map<string, Col> {
  const found = new Map<string, Map<number, Json>>();
  for (const [i, o] of objs) {
    for (const [k, v] of Object.entries(o)) {
      const vals = found.get(k);
      if (vals) vals.set(i, v);
      else found.set(k, new Map([[i, v]]));
    }
  }
  const cols = new Map<string, Col>();
  for (const [k, vals] of found) {
    const c = new Col([...path, k], objs, vals);
    cols.set(k, c);
    const subs = new Map<number, Obj>();
    let whole = true;
    for (const [i, v] of vals) {
      if (isFilled(v)) subs.set(i, v);
      else if (v !== null) whole = false;
    }
    const list = [...subs.values()];
    if (objs.size > 1 && 2 * subs.size >= objs.size && whole && !list.some(kindOf) && alike(list)) {
      c.kids = fields(subs, c.path, tabs, flat);
    } else {
      leaf(c, tabs);
      flat.push(c);
    }
  }
  return cols;
}

function leaf(c: Col, tabs: Tables): void {
  c.kids = null;
  const vals = new Map<number, Cell>();
  for (const [i, v] of c.vals) {
    const x = strip(v as Json, c.path, tabs);
    if (x !== MISS) vals.set(i, x);
  }
  c.vals = vals;
  c.cells = cellsOf(c);
}

function cellsOf(c: Col): Map<number, string> {
  const cells = new Map<number, string>();
  for (const [i, v] of c.vals) if (v !== KID) cells.set(i, cellOf(v as Json, c.inside));
  return cells;
}

const inWord = (ch: string): boolean => ch > "\x7f" || /[A-Za-z0-9]/.test(ch);

/** Les j derniers caracteres sont-ils partout une unite collee a un nombre, comme 12px ou 00Z ? */
const unit = (vs: readonly string[], j: number): boolean =>
  /[A-Za-z]/.test(vs[0][vs[0].length - j]) && vs.every((v) => v.length > j && /[0-9]/.test(v[v.length - j - 1]));

/** Debut et fin communs a tous les textes, jamais coupes dans un mot (12px : deux mots). */
function affix(vs: readonly string[]): [string, string] {
  const first = vs[0];
  const short = vs.reduce((n, v) => Math.min(n, v.length), Infinity);
  let i = 0;
  while (i < short && vs.every((v) => v[i] === first[i])) i += 1;
  while (i && inWord(first[i - 1])) i -= 1;
  let j = 0;
  while (i + j < short && vs.every((v) => v[v.length - 1 - j] === first[first.length - 1 - j])) j += 1;
  while (j && inWord(first[first.length - j]) && !unit(vs, j)) j -= 1;
  return [first.slice(0, i), first.slice(first.length - j)];
}

/** Une regle doit etre vraie pour au moins trois lignes sur quatre. */
const holds = (n: number, c: Col): boolean => 4 * n >= 3 * c.alive.size;

/** Cout des lignes qui contredisent une regle. */
function exceptions(c: Col, want: Map<number, Json>): number {
  const named = cost(" " + c.name + "=");
  let n = 0;
  for (const [i, x] of c.cells) if (!want.has(i) || !same(c.vals.get(i), want.get(i))) n += named + cost(" " + x);
  for (const i of want.keys()) if (!c.vals.has(i)) n += named + 1;
  return n;
}

/** Ecriture la moins chere d'un champ, sans modele. kinds : 0, nomme sur chaque ligne ; 1, ou une colonne ; 2, ou une fois dans
 *  l'en-tete, si toutes les lignes ont la meme valeur ; 3, ou une colonne sans son debut ni sa fin communs. */
function choose(c: Col, kinds: number): void {
  let total = 0;
  for (const x of c.cells.values()) total += cost(" " + x);
  c.mode = "opt";
  c.rule = null;
  c.price = cost(" " + c.name + "=") * c.cells.size + total;
  const gaps = c.alive.size - c.cells.size;
  const column = cost(" " + c.name) + gaps;
  if (kinds > 0 && column + total <= c.price) {
    c.mode = "pos";
    c.price = column + total;
  }
  const texts = [...c.vals.values()];
  const v = texts[0] as Json;
  if (kinds > 1 && !gaps && c.alive.size > 1 && !(isObj(v) && !Object.keys(v).length) && texts.every((x) => same(v, x))) {
    const text = typeof v === "string" ? ruleOf(esc(v)) : inline(v);
    const p = cost(" " + pathOf(c.path) + "=" + text);
    if (p <= c.price) {
      c.mode = "def";
      c.price = p;
      c.rule = text;
      c.want = new Map([...c.alive.keys()].map((i) => [i, v]));
    }
  }
  if (kinds > 2 && c.cells.size > 2 && 2 * c.cells.size > c.alive.size && texts.every((x) => typeof x === "string")) {
    const [pre, post] = affix(texts as string[]);
    const cells = new Map<number, string>();
    let p = column;
    for (const [i, x] of c.vals as Map<number, string>) {
      const core = x.slice(pre.length, x.length - post.length);
      if (!core) return;
      const w = wordOf(core, c.inside);
      cells.set(i, w);
      p += cost(" " + w);
    }
    const text = ruleOf(esc(pre) + "{}" + esc(post));
    p += cost(" " + pathOf(c.path) + "=" + text);
    if (p < c.price) {
      c.mode = "part";
      c.price = p;
      c.rule = text;
      c.cells = cells;
    }
  }
}

/** Valeur qu'un modele peut citer : un champ de la ligne, sa cle, ou ceux de la ligne parente. */
type Ref = { name: string; col: Col | null; vals: Map<number, Json>; texts: Map<number, string> };

/** Champs d'une table qu'un modele peut citer, et sa cle. */
function ownRefs(t: Table, flat: readonly Col[]): Ref[] {
  const out: Ref[] = [];
  for (const c of flat) {
    const name = pathOf(c.path);
    if (c.mode === "def" || c.mode === "tpl" || (t.kind !== "list" && name === "key")) continue;
    const texts = new Map<number, string>();
    for (const [i, v] of c.vals) {
      const x = textOf(v);
      if (x !== null) texts.set(i, x);
    }
    out.push({ name, col: c, vals: c.vals as Map<number, Json>, texts });
  }
  if (t.kind !== "list") {
    const keys = t.keys as string[];
    out.push({ name: "key", col: null, vals: new Map(keys.map((k, i) => [i, keyValue(k)])), texts: new Map(keys.entries()) });
  }
  return out;
}

/** Tout ce que les modeles de la table peuvent citer, avec les champs de la ligne parente. */
function allRefs(t: Table): Ref[] {
  const refs = [...t.refs];
  const up = t.parents[0];
  if (t.parents.length === 1 && up) {
    for (const r of up.refs) {
      const vals = new Map<number, Json>();
      const texts = new Map<number, string>();
      t.ups.forEach((at, i) => {
        const x = r.texts.get(at);
        if (x === undefined) return;
        vals.set(i, r.vals.get(at)!);
        texts.set(i, x);
      });
      refs.push({ name: "^" + r.name, col: null, vals, texts });
    }
  }
  return refs.filter((r) => new Set(r.texts.values()).size > 1);
}

type Model = { ok: number; rule: string; want: Map<number, Json>; used: Ref[] };

/** Ecrit un champ avec d'autres valeurs de la ligne. */
function template(c: Col, refs: readonly Ref[]): Model | null {
  const texts = new Map<number, string>();
  for (const [i, v] of c.vals) {
    const x = textOf(v);
    if (x !== null) texts.set(i, x);
  }
  const idx = [...texts.keys()].filter((i) => size(texts.get(i)!) > 1);
  if (idx.length < 2 || !holds(idx.length, c)) return null;
  const step = Math.max(1, Math.floor(idx.length / 16));
  const some = idx.filter((_, k) => k % step === 0);
  let best: Model | null = null;
  for (const p of new Set([idx[0], idx[Math.floor(idx.length / 2)], idx[idx.length - 1]])) {
    const s = texts.get(p)!;
    const found: [Ref, string][] = [];
    for (const r of refs) {
      const x = r.texts.get(p);
      if (x !== undefined && size(x) > 1 && s.includes(x)) found.push([r, x]);
    }
    found.sort((a, b) => size(b[1]) - size(a[1]));
    const here: [Ref, string][] = [];
    const seen = new Set<string>();
    for (const [r, x] of found) {
      if (seen.has(x) || r.col === c || r.col?.mode === "tpl") continue;
      const n = some.filter((i) => r.texts.get(i) && texts.get(i)!.includes(r.texts.get(i)!)).length;
      if (2 * n >= some.length) {
        seen.add(x);
        here.push([r, x]);
      }
    }
    for (const once of [true, false]) { // chaque valeur citee une seule fois, puis partout
      let parts: (string | Ref)[] = [s];
      for (const [r, x] of here.slice(0, 4)) {
        const out: (string | Ref)[] = [];
        let done = false;
        for (const y of parts) {
          if (typeof y !== "string" || !y.includes(x) || (done && once)) {
            out.push(y);
            continue;
          }
          done = true;
          const at = y.indexOf(x);
          (once ? [y.slice(0, at), y.slice(at + x.length)] : y.split(x)).forEach((b, k) => {
            if (k) out.push(r);
            if (b) out.push(b);
          });
        }
        parts = out;
      }
      const used = parts.filter((y) => typeof y !== "string");
      if (!used.length || used.length > MAX_REFS) continue;
      const alias = parts.length === 1 && same(used[0].vals.get(p), c.vals.get(p));
      if (!alias && typeof c.vals.get(p) !== "string") continue;
      const want = new Map<number, Json>();
      let ok = 0;
      for (const i of c.alive.keys()) {
        if (!used.every((r) => r.texts.has(i))) continue;
        const v = alias ? used[0].vals.get(i)! : parts.map((y) => (typeof y === "string" ? y : y.texts.get(i)!)).join("");
        want.set(i, v);
        if (c.cells.has(i) && same(v, c.vals.get(i))) ok += 1;
      }
      if (holds(ok, c) && (!best || ok > best.ok)) {
        const text = parts.map((y) => (typeof y === "string" ? esc(y) : "{" + y.name + "}")).join("");
        best = { ok, rule: alias ? text : parts.length === 1 ? q(text) : ruleOf(text), want, used };
      }
    }
  }
  return best;
}

/** Colonnes d'une table, et l'ecriture la moins chere de chacune. */
function columns(t: Table, tabs: Tables, level: number): void {
  const flat: Col[] = [];
  t.cols = fields(new Map(t.rows.entries()), [], tabs, flat);
  for (const c of flat) choose(c, level && level + 1);
  const some = level ? flat : flat.filter((c) => c.path.length === 1); // « names » : rien dans les objets
  t.refs = ownRefs(t, some);
  if (t.rows.length > 1 && !t.whole) {
    const refs = allRefs(t);
    for (const c of [...some].reverse()) {
      const f = c.cited ? null : template(c, refs);
      if (!f) continue;
      const p = cost(" " + pathOf(c.path) + "=" + f.rule) + exceptions(c, f.want);
      if (p >= c.price) continue;
      if (c.mode === "part") c.cells = cellsOf(c);
      c.mode = "tpl";
      c.price = p;
      c.rule = f.rule;
      c.want = f.want;
      for (const r of f.used) if (r.col) r.col.cited = true;
    }
  }
  if (!level) { // trois cases au plus (cle comprise), de champs simples
    let few = t.kind === "list" ? 0 : 1;
    for (const c of some.filter((x) => x.mode === "opt" && [...x.vals.values()].every((v) => v === null || (v !== KID && typeof v !== "object")))) {
      if (few >= FEW) break;
      choose(c, 1);
      if (c.mode === "pos") few += 1;
    }
  }
  const settle = (cols: Map<string, Col>): Col[] => {
    for (const c of cols.values()) {
      if (!c.kids) continue;
      const kids = [...c.kids.values()];
      c.solid = settle(c.kids);
      if (!c.solid.length) { // un champ cite par un modele reste visible sur la ligne
        c.solid = kids.filter((k) => k.cited);
        for (const k of c.solid) k.mode = "pos";
      }
      if (c.solid.length) {
        c.mode = c.solid.some((k) => k.mode === "pos" || k.mode === "part") ? "pos" : "def";
      } else { // aucun champ en colonne : objet en ligne
        for (const k of kids) k.mode = "in";
        leaf(c, tabs);
        choose(c, level ? 2 : 0);
      }
    }
    return [...cols.values()].filter((c) => c.mode !== "opt");
  };
  t.solid = settle(t.cols);
  t.refs = t.refs.filter((r) => !r.col || (r.col.mode !== "tpl" && r.col.mode !== "in"));
}

// --- encodeur --------------------------------------------------------------
/** Colonnes, puis regles, d'un en-tete. */
function headOf(cols: readonly Col[], names: string[], rules: string[]): void {
  for (const c of cols) {
    if (c.kids) {
      const inner: string[] = [];
      headOf(c.solid, inner, rules);
      if (inner.length) names.push(c.name + "{" + inner.join(" ") + "}");
    } else if (c.mode === "pos" || c.mode === "part") {
      names.push(c.name);
    }
    if (c.rule !== null) rules.push(pathOf(c.path) + "=" + c.rule);
  }
}

/** Cases, puis « nom=valeur », d'un objet de la i-eme ligne. */
function rowOf(cols: Map<string, Col>, solid: readonly Col[], o: Obj, i: number): string[] {
  const cells: string[] = [];
  const named: string[] = [];
  for (const c of solid) {
    const v: Cell = c.vals.has(i) ? c.vals.get(i)! : MISS;
    if (c.kids) {
      const inner = isFilled(v) ? rowOf(c.kids, c.solid, v, i) : null;
      if (c.mode === "pos") cells.push(inner ? "{" + inner.join(" ") + "}" : v === MISS ? "-" : "null");
      else if (inner) named.push(...inner.map((x) => c.name + "." + x));
      else named.push(c.name + (v === MISS ? "=-" : "=null"));
    } else if (c.mode === "pos" || c.mode === "part") {
      cells.push(c.cells.get(i) ?? "-");
    } else if (v === MISS) {
      if (c.want.has(i)) named.push(c.name + "=-");
    } else if (v !== KID && !(c.want.has(i) && same(v, c.want.get(i)))) {
      named.push(c.name + "=" + c.cells.get(i)!);
    }
  }
  for (const k of Object.keys(o)) {
    const c = cols.get(k)!;
    if (c.mode === "opt" && c.cells.has(i)) named.push(c.name + "=" + c.cells.get(i)!);
  }
  return [...cells, ...named];
}

/** Une table racine et ses listes filles : les en-tetes, puis les lignes. */
function section(root: string[], value: Json, kind: Kind, level: number, lines: string[]): void {
  const [tabs, order] = gather(root, value, kind, level);
  for (const t of tabs.values()) {
    columns(t, level ? tabs : new Map(), level);
    const n = t.rows.length;
    const size = t.kind === "list" ? `[${n}]` : t.kind === "map" ? `{${t.count}}` : `{${t.count}}[${n}]`;
    const up = t.parents.length === 1 && !t.parents[0] ? "" : "^" + t.parents.map((p) => (p ? pathOf(p.path) || "@" : ".")).join(",");
    const names = t.kind === "list" ? [] : ["key"];
    const rules: string[] = [];
    headOf(t.solid, names, rules);
    lines.push(["@" + titleOf(t.path) + size + up, ...rules, ...names].join(" ")); // mieux lu que les regles a la fin
  }
  for (const [depth, t, i, up] of order) {
    const words = [...(t.kind === "list" ? [] : [wordOf(t.keys[i]!)]), ...rowOf(t.cols, t.solid, t.rows[i], i)];
    const tag = up && up.kids.length > 1 ? pathOf(t.path) + "> " : "";
    lines.push(" ".repeat(depth) + tag + (words.join(" ") || "."));
  }
}

/** Racine : ses tables (meme dans des objets imbriques) et ses champs simples. */
function splitRoot(o: Obj, path: string[], roots: [string[], Json, Kind][]): Obj {
  const rest: Obj = {};
  for (const [k, v] of Object.entries(o)) {
    const kind = kindOf(v);
    if (kind) {
      roots.push([[...path, k], v, kind]);
    } else if (isFilled(v)) {
      const before = roots.length;
      const left = splitRoot(v, [...path, k], roots);
      if (Object.keys(left).length || roots.length === before) put(rest, k, left);
    } else {
      put(rest, k, v);
    }
  }
  return rest;
}

/** Document JSON -> arbre v2. `decodeTreeV2` redonne exactement `data`. */
export function encodeTreeV2(data: Json, level: TreeV2Level = "columns"): string {
  const n = TREE_V2_LEVELS.indexOf(level);
  if (n < 0) throw fail(`unknown level: ${show(String(level))}, one of ${TREE_V2_LEVELS.join(", ")}`);
  check(data);
  const roots: [string[], Json, Kind][] = [];
  const kind = kindOf(data);
  let rest: Obj = {};
  if (kind) roots.push([[], data, kind]);
  else if (isFilled(data)) rest = splitRoot(data, [], roots);
  else return "@= " + inline(data);
  const simple = Object.entries(rest).map(([k, v]) => nameOf(k) + "=" + cellOf(v));
  const lines = simple.length ? ["@ " + simple.join(" ")] : [];
  for (const [path, v, k] of roots) section(path, v, k, n, lines);
  return lines.join("\n");
}

// --- decodeur --------------------------------------------------------------
/** s[i] est-il un espace, ou la fin du texte ? */
const atGap = (s: string, i: number): boolean => i >= s.length || SP.includes(s[i]);

function trim(s: string): string {
  let a = 0;
  let b = s.length;
  while (a < b && SP.includes(s[a])) a += 1;
  while (b > a && SP.includes(s[b - 1])) b -= 1;
  return s.slice(a, b);
}

/** Texte entre guillemets qui commence en i -> [texte, suite]. */
function readString(s: string, i: number): [string, number] {
  let j = i + 1;
  while (j < s.length && s[j] !== '"') j += s[j] === "\\" ? 2 : 1;
  if (j >= s.length) throw fail(`unclosed quotes: ${show(s.slice(i))}`);
  try {
    return [JSON.parse(s.slice(i, j + 1)) as string, j + 1];
  } catch {
    throw fail(`unreadable string: ${show(s.slice(i, j + 1))}`);
  }
}

/** Position apres le crochet qui ferme celui de s[i]. */
function closing(s: string, i: number): number {
  const want: string[] = [];
  let j = i;
  while (j < s.length) {
    const c = s[j];
    if (c === '"') {
      j = readString(s, j)[1];
      continue;
    }
    if (c === "[" || c === "{") want.push(c === "[" ? "]" : "}");
    else if (c === "]" || c === "}") {
      if (want.pop() !== c) break;
      if (!want.length) return j + 1;
    }
    j += 1;
  }
  throw fail(`unbalanced brackets: ${show(s.slice(i))}`);
}

function atom(w: string): Json {
  if (w === "null") return null;
  if (w === "true" || w === "false") return w === "true";
  if (!NUM.test(w)) return w;
  const v = Number(w);
  if (!Number.isFinite(v)) throw fail(`number too large: ${w.slice(0, 60)}`);
  return v;
}

/** Nom nu ou entre guillemets a partir de i -> [nom, suite]. */
function readName(s: string, i: number): [string, number] {
  if (s[i] === '"') return readString(s, i);
  let j = i;
  while (j < s.length && !STOP.includes(s[j])) j += 1;
  if (j === i) throw fail(`name expected: ${show(s.slice(i))}`);
  return [s.slice(i, j), j];
}

function readPath(s: string, i: number): [string[], number] {
  const p: string[] = [];
  for (;;) {
    const [k, j] = readName(s, i);
    p.push(k);
    if (s[j] !== ".") return [p, j];
    deeper(p.length);
    i = j + 1;
  }
}

/** Valeur en ligne a partir de i -> [valeur, suite]. Lit aussi l'ecriture v1 : [a,b], {k:v}. */
function readValue(s: string, i: number, depth = 0): [Json, number] {
  const c = i < s.length ? s[i] : "";
  if (c === "?" && (atGap(s, i + 1) || ",]}{".includes(s[i + 1]))) {
    if (s[i + 1] !== "{") return [{ [UNKNOWN]: {} }, i + 1];
    const [d, j] = readValue(s, i + 1, deeper(depth));
    return [{ [UNKNOWN]: d }, j];
  }
  if (c === '"') return readString(s, i);
  if (c === "[" || c === "{") {
    const end = c === "[" ? "]" : "}";
    const list: Json[] = [];
    const obj: Obj = {};
    depth = deeper(depth);
    i += 1;
    for (;;) {
      while (i < s.length && (s[i] === "," || SP.includes(s[i]))) i += 1;
      if (s[i] === end) return [c === "[" ? list : obj, i + 1];
      if (i >= s.length) throw fail(`'${end}' expected: ${show(s)}`);
      let v: Json;
      if (c === "[") {
        [v, i] = readValue(s, i, depth);
        list.push(v);
        continue;
      }
      let k: string;
      if (s[i] === '"') {
        [k, i] = readString(s, i);
      } else {
        let j = i;
        while (j < s.length && !(SP + ',:="[]{}').includes(s[j])) j += 1;
        k = s.slice(i, j);
        i = j;
      }
      if (s[i] !== "=" && s[i] !== ":") throw fail(`'name=value' expected: ${show(s)}`);
      i += 1;
      while (i < s.length && SP.includes(s[i])) i += 1;
      if (has(obj, k)) throw fail(`field written twice: ${show(k)}`);
      [v, i] = readValue(s, i, depth);
      put(obj, k, v);
    }
  }
  let j = i;
  while (j < s.length && !(SP + ',]}"[{').includes(s[j])) j += 1;
  if (j === i) throw fail(`value expected: ${show(s)}`);
  return [atom(s.slice(i, j)), j];
}

/** Une case -> sa valeur ; MISS pour « - ». */
function readCell(w: string): Json | typeof MISS {
  if (w === "-") return MISS;
  if (w[0] === '"' || w[0] === "[" || w[0] === "{" || w === "?" || w.startsWith("?{")) {
    const [v, j] = readValue(w, 0);
    ended(w, j);
    return v;
  }
  return atom(readWord(w));
}

/** Une case toujours lue comme du texte. */
function readWord(w: string): string {
  if (!w.includes('"')) return w;
  const [v, j] = w[0] === '"' ? readString(w, 0) : ["", 0];
  ended(w, j);
  return v;
}

function ended(w: string, j: number): void {
  if (j !== w.length) throw fail(`unexpected text next to a value: ${show(w)}`);
}

/** Mots d'une ligne ; "...", [...] et {...} gardent leurs espaces. */
function splitWords(s: string, seps = SP): string[] {
  const out: string[] = [];
  let i = 0;
  while (i < s.length) {
    if (seps.includes(s[i])) {
      i += 1;
      continue;
    }
    const a = i;
    while (i < s.length && !seps.includes(s[i])) {
      if (s[i] === '"') i = readString(s, i)[1];
      else if ((s[i] === "[" || s[i] === "{") && (i === a || s[i - 1] === "=" || s[i - 1] === "?")) i = closing(s, i);
      else i += 1;
    }
    out.push(s.slice(a, i));
  }
  return out;
}

/** « nom=valeur » -> [chemin, texte de la valeur] ; null si ce n'en est pas un. */
function readNamed(w: string): [string[], string] | null {
  if (!w.includes("=")) return null;
  try {
    const [p, j] = readPath(w, 0);
    return w[j] === "=" ? [p, w.slice(j + 1)] : null;
  } catch (e) {
    if (e instanceof TreeIndentedError) return null;
    throw e;
  }
}

const HOLE = Symbol("{}");
type Cited = { up: boolean; id: string };
type Part = string | Cited | typeof HOLE;

/** « a{b.c}d{^e} » -> ["a", b.c, "d", ^e] ; {} -> HOLE ; {{ et }} : des accolades. */
function readModel(s: string): Part[] {
  const parts: Part[] = [];
  let buf = "";
  let i = 0;
  while (i < s.length) {
    const two = s.slice(i, i + 2);
    if (two === "{{" || two === "}}") {
      buf += s[i];
      i += 2;
    } else if (s[i] === "{") {
      let x: Part = HOLE;
      let j = i + 1;
      if (s[j] !== "}") {
        const up = s[j] === "^";
        const [p, k] = readPath(s, up ? j + 1 : j);
        x = { up, id: pathOf(p) };
        j = k;
      }
      if (s[j] !== "}") throw fail(`'}' expected in a rule: ${show(s)}`);
      if (buf) parts.push(buf);
      parts.push(x);
      buf = "";
      i = j + 1;
    } else if (s[i] === "}") {
      throw fail(`lone '}' in a rule: ${show(s)}`);
    } else {
      buf += s[i];
      i += 1;
    }
  }
  if (buf) parts.push(buf);
  return parts;
}

type Start = { path: string[]; keys: string | null; rows: string | null; ups: string[]; at: number };

/** Debut d'un en-tete, « @chemin{K}[N]^parents » ; null si ce n'en est pas un. Un parent : un chemin, « @ » (la liste
 *  racine) ou « . » (la racine). */
function readStart(s: string): Start | null {
  let path: string[] = [];
  let i = 1;
  const sizes: (string | null)[] = [];
  const ups: string[] = [];
  try {
    if (s[1] !== "{" && s[1] !== "[") [path, i] = readPath(s, 1);
    for (const [a, b] of ["{}", "[]"]) {
      let n: string | null = null;
      if (s[i] === a) {
        const j = s.indexOf(b, i);
        n = s.slice(i + 1, j);
        i = j + 1;
        if (!i || !COUNT.test(n)) return null;
      }
      sizes.push(n);
    }
    while (s[i] === (ups.length ? "," : "^")) {
      i += 1;
      if (s[i] === "@" || s[i] === ".") {
        ups.push(s[i]);
        i += 1;
      } else {
        const [p, j] = readPath(s, i);
        ups.push(pathOf(p));
        i = j;
      }
    }
  } catch (e) {
    if (e instanceof TreeIndentedError) return null;
    throw e;
  }
  const [keys, rows] = sizes;
  return (keys === null && rows === null) || !atGap(s, i) ? null : { path, keys, rows, ups, at: i };
}

type Column = { name: string; id: string; kids: Column[] | null };
/** Regle d'un champ : son chemin, et les cles de ses debuts (a, a.b, a.b.c). */
type Rule = { path: string[]; ids: string[] };
type Common = Rule & { value: Json; size: number };
type Template = Rule & { parts: (string | Cited)[]; alias: boolean };

/** Un en-tete lu. n, keys : nombres annonces ; seen, seenKeys : nombres lus. */
class Head {
  cols: Column[] = [];
  common = new Map<string, Common>();
  models = new Map<string, Template>();
  parts = new Map<string, [pre: string, post: string]>();
  seen = 0;
  seenKeys = 0;
  constructor(readonly path: string[], readonly kind: Kind, readonly n: number | null, readonly keys: number | null) {}
}

function readHead(body: string, n: number): [Head, string[]] {
  const start = readStart(body);
  if (!start) throw fail(`line ${n}: unreadable header: ${show(body)}`);
  const { path, keys, rows, ups } = start;
  const num = (x: string | null): number | null => (x ? Number(x) : null);
  const h = keys === null ? new Head(path, "list", num(rows), null)
    : rows === null ? new Head(path, "map", num(keys), null) : new Head(path, "lists", num(rows), num(keys));
  readCols(body, start.at, h, h.cols, [], 0);
  if (h.kind !== "list") {
    const first = h.cols.shift();
    if (first?.name !== "key" || first.kids) throw fail(`line ${n}: first column 'key' expected`);
  }
  once(h.cols);
  for (const id of h.parts.keys()) if (!hasCell(h.cols, id)) throw fail(`line ${n}: no cell for '{}': ${id}`);
  return [h, ups];
}

function hasCell(cols: readonly Column[], id: string): boolean {
  return cols.some((c) => (c.kids ? hasCell(c.kids, id) : c.id === id));
}

function once(cols: readonly Column[]): void {
  if (new Set(cols.map((c) => c.name)).size < cols.length) {
    throw fail(`column declared twice: ${cols.map((c) => c.name).join(" ").slice(0, 80)}`);
  }
}

/** Colonnes « nom » et « nom{...} », et regles « nom=texte », a partir de i -> suite. */
function readCols(s: string, i: number, h: Head, cols: Column[], path: string[], depth: number): number {
  for (;;) {
    while (i < s.length && SP.includes(s[i])) i += 1;
    if (i >= s.length || s[i] === "}") {
      if (i < s.length !== depth > 0) throw fail(`unbalanced '{}' in a header: ${show(s)}`);
      return i + 1;
    }
    const [p, j] = readPath(s, i);
    if (s[j] === "=" && !depth) {
      i = readRule(s, j + 1, h, p);
      continue;
    }
    if (p.length > 1 || !(atGap(s, j) || s[j] === "{" || s[j] === "}")) throw fail(`unreadable column: ${show(s.slice(i))}`);
    const here = [...path, p[0]];
    const c: Column = { name: p[0], id: pathOf(here), kids: null };
    i = j;
    if (s[j] === "{") {
      c.kids = [];
      i = readCols(s, j + 1, h, c.kids, here, deeper(depth));
      once(c.kids);
      if (!c.kids.length) throw fail(`object without columns: ${show(c.name)}`);
    }
    cols.push(c);
  }
}

/** Regle du champ p, dont le texte commence en i -> suite. */
function readRule(s: string, i: number, h: Head, p: string[]): number {
  const id = pathOf(p);
  const rule: Rule = { path: p, ids: p.map((_, k) => pathOf(p.slice(0, k + 1))) };
  if (h.common.has(id) || h.models.has(id) || h.parts.has(id)) throw fail(`rule written twice: ${id}`);
  let j = s.startsWith("?{", i) ? i + 1 : i;
  if (s[j] === "[" || isObject(s, j)) j = closing(s, j);
  while (!atGap(s, j)) j = s[j] === '"' ? readString(s, j)[1] : j + 1; // un nom cite peut etre entre guillemets
  const w = s.slice(i, j);
  if (w === "" || w === "-") throw fail(`value expected: ${id}=`);
  if (w[0] === "[" || w === "?" || w.startsWith("?{") || isObject(w, 0)) {
    const value = readCell(w) as Json;
    h.common.set(id, { ...rule, value, size: weight(value) });
    return j;
  }
  const quoted = w[0] === '"';
  const parts = readModel(quoted ? readWord(w) : w);
  if (!quoted && parts.some((x) => typeof x === "string" && x.includes('"'))) ended(w, 0);
  const refs = parts.filter((x) => typeof x !== "string");
  const hole = parts.indexOf(HOLE);
  if (hole >= 0) {
    if (refs.length > 1) throw fail(`'{}' stands alone in a rule: ${show(w)}`);
    h.parts.set(id, [parts.slice(0, hole).join(""), parts.slice(hole + 1).join("")]);
  } else if (refs.length) {
    if (refs.length > MAX_REFS) throw fail(`more than ${MAX_REFS} references in a rule: ${show(w)}`);
    h.models.set(id, { ...rule, parts: parts as (string | Cited)[], alias: parts.length === 1 && !quoted });
  } else {
    const text = parts.join("");
    h.common.set(id, { ...rule, value: quoted ? text : atom(text), size: 16 + text.length });
  }
  return j;
}

/** « {nom=... » est un objet ; « {nom} », « {^nom} » et « {} » sont des renvois. */
function isObject(s: string, i: number): boolean {
  if (s[i] !== "{") return false;
  try {
    const c = s[readPath(s, i + 1)[1]];
    return c === "=" || c === ":";
  } catch (e) {
    if (e instanceof TreeIndentedError) return false;
    throw e;
  }
}

/** Poids d'une valeur, pour borner ce que les regles produisent. */
function weight(v: Json): number {
  if (typeof v === "string") return 16 + v.length;
  if (Array.isArray(v)) return v.reduce<number>((n, x) => n + weight(x), 16);
  return isObj(v) ? Object.entries(v).reduce((n, [k, x]) => n + k.length + weight(x), 16) : 16;
}

function copy(v: Json): Json {
  if (Array.isArray(v)) return v.map(copy);
  if (!isObj(v)) return v;
  const out: Obj = {};
  for (const [k, x] of Object.entries(v)) put(out, k, copy(x));
  return out;
}

/** o[k], cree vide s'il manque ; une erreur si ce n'est pas un objet. */
function within(o: Obj, k: string, n: number): Obj {
  if (!has(o, k)) put(o, k, {});
  const v = o[k];
  if (!isObj(v)) throw fail(`line ${n}: ${show(k)} is not an object`);
  return v;
}

function write(o: Obj, path: readonly string[], v: Json, n: number): void {
  for (const k of path.slice(0, -1)) o = within(o, k, n);
  const last = path[path.length - 1];
  if (has(o, last)) throw fail(`line ${n}: field written twice: ${pathOf(path)}`);
  put(o, last, v);
}

/** Le champ est-il deja ecrit ? */
function written(o: Obj, path: readonly string[]): boolean {
  let v: Json = o;
  for (const k of path) {
    if (!isObj(v) || !has(v, k)) return false;
    v = v[k];
  }
  return true;
}

/** Une ligne lue : son objet, les valeurs qu'un modele peut citer, les champs fermes (« - » ou {}), ceux qu'une regle a
 *  remplis, et les listes filles deja commencees. */
class Line {
  o: Obj = {};
  said = new Map<string, [value: Json, text: string]>();
  closed = new Set<string>();
  filled = new Set<string>();
  lists = new Set<string>();
  constructor(readonly head: Head) {}
  /** Note une valeur citee : un texte, ou un nombre comme il est ecrit. */
  say(id: string, v: Json, w: string): void {
    if (typeof v === "string") this.said.set(id, [v, v]);
    else if (typeof v === "number") this.said.set(id, [v, w]);
  }
}

class Reader {
  data: Obj = {};
  whole: Json | undefined; // la liste ou l'objet racine, sans nom
  root: Head | null = null;
  /** Lignes lues par table, pour la ligne @end. */
  readonly rows = new Map<string, number>();
  private heads = new Map<string, Head>();
  private kids = new Map<string, Map<string, Head>>();
  private cited = new Set<string>();
  private stack: Line[] = [];
  private widths = [0];
  constructor(private lenient: boolean, private warnings: string[] | undefined, private room: number) {}

  warn(msg: string): void {
    if (!this.lenient) throw fail(msg);
    this.warnings?.push(msg);
  }

  /** Valeur de « nom=texte » ; rien apres le = : un texte coupe. */
  given(text: string, w: string, n: number): Json | typeof MISS {
    if (text) return readCell(text);
    this.warn(`line ${n}: value expected: ${show(w)}`);
    return "";
  }

  /** Compte ce que les regles coutent : un texte d'un Mo ne doit pas pouvoir en produire des milliers. */
  private pay(n: number): void {
    this.room -= n;
    if (this.room < 0) throw fail("the rules of this text produce too much data");
  }

  /** La ligne laisse-t-elle une regle donner ce champ ? */
  private free(line: Line, r: Rule): boolean {
    this.pay(16 * r.path.length);
    let o: Json = line.o;
    const last = r.path.length - 1;
    for (let k = 0; k <= last; k += 1) {
      if (line.closed.has(r.ids[k]) || !isObj(o)) return false;
      if (k < last) o = has(o, r.path[k]) ? o[r.path[k]] : {};
      else if (has(o, r.path[k])) return false;
    }
    return true;
  }

  /** Valeurs communes, puis modeles. */
  private rules(line: Line, up: Line | undefined, n: number): void {
    for (const [id, r] of line.head.common) {
      if (!this.free(line, r)) continue;
      this.pay(r.size);
      write(line.o, r.path, copy(r.value), n);
      line.filled.add(id);
    }
    for (const [id, r] of line.head.models) {
      if (!this.free(line, r)) continue;
      const out: Json[] = [];
      for (const part of r.parts) {
        if (typeof part === "string") {
          out.push(part);
          continue;
        }
        const said = (part.up ? up : line)?.said.get(part.id);
        if (!said) break; // ni un texte ni un nombre : la regle ne dit rien
        out.push(said[r.alias ? 0 : 1]);
      }
      if (out.length < r.parts.length) continue;
      const v = r.alias ? out[0] : out.join("");
      this.pay(typeof v === "string" ? v.length : 0);
      write(line.o, r.path, v, n);
      line.filled.add(id);
    }
  }

  /** Cases dans l'ordre des colonnes, puis nom=valeur -> objet. */
  private cells(cols: readonly Column[], words: readonly string[], path: string, line: Line, n: number): Obj {
    const o: Obj = {};
    let at = 0;
    for (const c of cols) {
      if (at === words.length || readNamed(words[at])) {
        this.warn(`line ${n}: value missing for ${c.id}`);
        break;
      }
      const w = words[at];
      at += 1;
      let v: Json | typeof MISS;
      const part = line.head.parts.get(c.id);
      if (c.kids && w[0] === "{") {
        ended(w, closing(w, 0));
        const inner = splitWords(w.slice(1, -1), SP + ",");
        v = inner.length ? this.cells(c.kids, inner, c.id, line, n) : {};
        if (!inner.length) line.closed.add(c.id);
      } else if (part) {
        v = w === "-" ? MISS : part[0] + readWord(w) + part[1];
      } else {
        v = readCell(w);
      }
      if (v === MISS) {
        line.closed.add(c.id);
      } else {
        put(o, c.name, v);
        if (this.cited.has(c.id)) line.say(c.id, v, w);
      }
    }
    for (const w of words.slice(at)) {
      const got = readNamed(w);
      if (!got) throw fail(`line ${n}: 'name=value' expected: ${show(w)} (a text with a space needs quotes)`);
      const [p, text] = got;
      const v = this.given(text, w, n);
      const id = (path ? path + "." : "") + pathOf(p);
      if (line.closed.has(id) || written(o, p)) throw fail(`line ${n}: field written twice: ${pathOf(p)}`);
      if (v === MISS) {
        line.closed.add(id);
      } else {
        write(o, p, v, n);
        if (this.cited.has(id)) line.say(id, v, text);
      }
    }
    return o;
  }

  header(body: string, n: number): void {
    const [h, ups] = readHead(body, n);
    const id = pathOf(h.path);
    if (!ups.length || ups.includes(".")) {
      this.close();
      this.heads = new Map();
      this.kids = new Map();
      this.cited = new Set();
      this.root = h;
      this.stack = [];
      this.widths = [0];
      const box: Json = h.kind === "list" ? [] : {};
      if (this.whole !== undefined || (!h.path.length && Object.keys(this.data).length)) {
        throw fail(`line ${n}: the root is already written`);
      }
      if (h.path.length) write(this.data, h.path, box, n);
      else this.whole = box;
    } else if (!this.root) {
      throw fail(`line ${n}: child list without its parent list`);
    }
    if (this.heads.has(id)) throw fail(`line ${n}: list declared twice: ${id || "@"}`);
    const parents = ups.filter((u) => u !== ".").map((u) => (u === "@" ? "" : u));
    for (const u of parents) {
      if (!this.kids.has(u)) this.kids.set(u, new Map());
      this.kids.get(u)!.set(id, h);
    }
    this.heads.set(id, h);
    for (const m of h.models.values()) {
      for (const x of m.parts) {
        if (typeof x === "string") continue;
        this.cited.add(x.id);
        for (const t of x.up ? parents.map((u) => this.heads.get(u)) : [h]) {
          if (t && (t.common.has(x.id) || t.models.has(x.id)) && (t.kind === "list" || x.id !== "key")) {
            throw fail(`line ${n}: a rule cites ${x.id}, given by another rule`);
          }
        }
      }
    }
  }

  /** Fin d'une section : les nombres annonces sont-ils les bons ? */
  close(): void {
    for (const [id, h] of this.heads) {
      this.rows.set(id, (this.rows.get(id) ?? 0) + h.seen);
      for (const [said, seen, what] of [[h.n, h.seen, "rows"], [h.keys, h.seenKeys, "keys"]] as const) {
        if (said !== null && said !== seen) this.warn(`${id || "@"}: ${said} ${what} announced, ${seen} written`);
      }
    }
  }

  row(line: string, body: string, n: number): void {
    if (!this.root) throw fail(`line ${n}: no list declared before this row`);
    let depth = 0;
    while (SP.includes(line[depth])) depth += 1;
    if (this.lenient) {
      while (this.widths.length > 1 && depth < this.widths[this.widths.length - 1]) this.widths.pop();
      if (depth > this.widths[this.widths.length - 1]) this.widths.push(depth);
      depth = this.widths.length - 1;
    }
    if (depth > this.stack.length) throw fail(`line ${n}: element without a parent (indentation)`);
    deeper(depth);
    this.stack.length = depth;
    const up: Line | undefined = this.stack[depth - 1];
    const words = splitWords(body);
    const heads = up ? this.kids.get(pathOf(up.head.path)) : new Map([["", this.root]]);
    if (!heads) throw fail(`line ${n}: no child list declared here`);
    let h = heads.values().next().value as Head | undefined;
    if (heads.size > 1) {
      h = undefined;
      const w = words[0];
      if (w.endsWith(">")) {
        const [p, j] = readPath(w, 0);
        if (j === w.length - 1) h = heads.get(pathOf(p));
      }
      if (!h) throw fail(`line ${n}: 'name>' expected, one of ${[...heads.keys()].slice(0, 9).join(", ")}`);
      words.shift();
    }
    h = h!;
    let key: string | null = null;
    if (h.kind !== "list") {
      if (!words.length) throw fail(`line ${n}: key expected`);
      key = readWord(words.shift()!);
    } else if (words.length === 1 && words[0] === ".") {
      words.length = 0;
    }
    const cur = new Line(h);
    cur.o = this.cells(h.cols, words, "", cur, n);
    if (key !== null) cur.said.set("key", [keyValue(key), key]);
    this.rules(cur, up, n);
    this.store(h, key, cur.o, up, n);
    this.stack.push(cur);
  }

  /** Range un element dans la liste (ou l'objet) qui le contient. */
  private store(h: Head, key: string | null, o: Obj, up: Line | undefined, n: number): void {
    let box: Json;
    if (!up) {
      box = h.path.length ? h.path.reduce<Json>((v, k) => (v as Obj)[k], this.data) : this.whole!;
    } else {
      const id = pathOf(h.path);
      const last = h.path[h.path.length - 1];
      let parent = up.o;
      for (const k of h.path.slice(0, -1)) parent = within(parent, k, n);
      if (!up.lists.has(id)) {
        if (has(parent, last) && !up.filled.has(id)) throw fail(`line ${n}: field written twice: ${id}`);
        up.lists.add(id);
        put(parent, last, h.kind === "list" ? [] : {});
      }
      box = parent[last];
    }
    if (h.kind === "list") {
      (box as Json[]).push(o);
    } else if (h.kind === "map") {
      if (has(box as Obj, key!)) throw fail(`line ${n}: key written twice: ${show(key!)}`);
      put(box as Obj, key!, o);
    } else {
      if (!has(box as Obj, key!)) {
        h.seenKeys += 1;
        put(box as Obj, key!, []);
      }
      ((box as Obj)[key!] as Json[]).push(o);
    }
    h.seen += 1;
  }
}

/** Lignes [numero, ligne, ligne sans ses espaces] sans les vides, et mots de la ligne @end qui finit le texte. end : cette
 *  ligne doit y etre. */
function linesOf(text: string, end = false): [[number, string, string][], string[]] {
  const lines: [number, string, string][] = [];
  text.split("\n").forEach((line, i) => {
    const body = trim(line);
    if (body) lines.push([i + 1, line, body]);
  });
  const last = lines[lines.length - 1];
  if (last && last[1].startsWith("@end") && atGap(last[1], 4)) return [lines.slice(0, -1), splitWords(last[2]).slice(1)];
  if (end) throw fail("no @end: this text may be cut");
  return [lines, []];
}

/** Arbre v2 -> document JSON. Strict : tout ecart leve TreeIndentedError. lenient accepte un nombre de lignes faux, des
 *  cases manquantes en fin de ligne et n'importe quelle largeur d'indentation ; chaque ecart est ajoute a `warnings`.
 *  maxExpanded borne ce que les regles de l'en-tete peuvent produire. */
export function decodeTreeV2(text: string, opts: TreeV2Options = {}): Json {
  const r = new Reader(opts.lenient ?? false, opts.warnings, opts.maxExpanded ?? MAX_EXPANDED);
  const [lines, foot] = linesOf(text, opts.end);
  for (const [n, line, body] of lines) {
    if (line.startsWith("@=")) {
      let i = 2;
      while (i < body.length && SP.includes(body[i])) i += 1;
      const [v, j] = readValue(body, i);
      if (j !== body.length || lines.length > 1 || foot.length) throw fail(`line ${n}: a root value stands alone`);
      return v;
    }
    if (line[0] !== "@") {
      r.row(line, body, n);
    } else if (!atGap(line, 1)) {
      r.header(body, n);
    } else {
      if (r.root) throw fail(`line ${n}: root fields come first`);
      const words = splitWords(body.slice(1));
      for (const w of words.length ? words : [""]) {
        const got = readNamed(w);
        if (!got || got[0].length !== 1) throw fail(`line ${n}: 'name=value' expected: ${show(w)}`);
        const v = r.given(got[1], w, n);
        if (v !== MISS) write(r.data, got[0], v, n);
      }
    }
  }
  r.close();
  for (const w of foot) {
    const got = readNamed(w);
    if (!got) throw fail(`@end: 'name=rows' expected: ${show(w)}`);
    const id = pathOf(got[0]);
    const seen = r.rows.get(id) ?? 0;
    if (got[1] !== String(seen)) r.warn(`@end: ${id}: ${got[1].slice(0, 20)} rows announced, ${seen} written`);
  }
  return r.whole !== undefined ? r.whole : r.data;
}

/** Le texte est-il un arbre v2 ? Sa premiere ligne en @ suffit : `@ nom=`, `@=`, ou un en-tete sans « : » (un en-tete v1
 *  en a toujours un, et sa racine commence par @@). */
export function isTreeV2(text: string): boolean {
  let i = text[0] === "@" ? 0 : text.indexOf("\n@") + 1;
  if (!i && text[0] !== "@") return false;
  const end = text.indexOf("\n", i);
  const line = trim(text.slice(i, end < 0 ? text.length : end));
  return atGap(line, 1) || line[1] === "=" || readStart(line) !== null;
}

// --- consigne --------------------------------------------------------------
const DEMO: Json = {
  status: "open",
  orders: [
    { id: "o1", client: "Anne Roy", total: 12.5, ship: { city: "Laval", zip: "H7A" }, currency: "CAD", url: "https://x.io/o/o1",
      lines: [{ sku: "A7", qty: 2 }, { sku: "B1", qty: 1 }] },
    { id: "o2", client: "Cote", total: 8, ship: { city: "Levis", zip: "G6V" }, currency: "CAD", note: "gift", url: "https://x.io/o/o2" },
    { id: "o3", client: "Morin", total: 4, currency: "CAD", url: "https://x.io/o/o3", lines: [{ sku: "A7", qty: 9 }] },
    { id: "o4", client: "Gagnon", total: 31, ship: { city: "Gaspe", zip: "G4X" }, currency: "CAD", url: "https://x.io/o/o4" },
  ],
};
const GUIDE: readonly (readonly [string, string])[] = [
  ["", "AMTHE tree, same content as JSON:"],
  ["root", "`@ a=1`: document fields."],
  ["table", "`@name[N] a b`: N items, one per line, values in the order of columns a b."],
  ["missing", "`-`: no such field."],
  ["named", "`c=v` on a line: one more field."],
  ["object", "`o{x y}`: object o with fields x y, also in `{ }` on the lines."],
  ["map", "`@name{N} key a`: N entries, each line starts with its key."],
  ["child", "`@name[N]^parent`: child list, indented under its parent."],
  ["tag", "`name>`: line of the list name."],
  ["except", "`c=v` on an `@` line: every item has it, unless its line says `c=...`."],
  ["model", "`{id}` there: the item's id."],
  ["parent", "`{^id}` there: the parent's id."],
  ["part", "`{}` there: what the line gives; answer with the whole text."],
  ["inline", "`[a b]`: list. `{x=1}`: object."],
  ["unknown", "`?`: unknown."],
];

/** Ecritures d'un arbre v2 qu'il faut expliquer. Les autres (colonnes, `nom=valeur`, listes...) se lisent mieux sans explication :
 *  mesure sur de petits modeles, docs/BENCHMARK_ARBRE_V2.md. */
function features(text: string): Set<string> {
  const out = new Set([""]);
  const parents = new Set<string>();
  const given = new Set<string>();
  for (const [n, raw, body] of linesOf(text)[0]) {
    const row = raw[0] !== "@";
    let line = raw;
    if (!row && !atGap(line, 1) && line[1] !== "=") {
      const [h, all] = readHead(body, n);
      const ups = all.filter((u) => u !== ".");
      if (h.cols.some((c) => c.kids)) out.add("object");
      if (ups.length) out.add("child");
      if (ups.some((u) => parents.has(u))) out.add("tag");
      if (h.parts.size) out.add("part");
      for (const u of ups) parents.add(u);
      for (const m of h.models.values()) for (const x of m.parts) if (typeof x !== "string") out.add(x.up ? "parent" : "model");
      for (const r of [...h.common.values(), ...h.models.values()]) given.add(nameOf(r.path[r.path.length - 1]!).replace(/^".*/, '""'));
      line = [...h.common.values()].map((r) => r.value).filter((v) => typeof v === "object" && v !== null).map(inline).join(" ");
    }
    const rest = line.replace(/"(?:[^"\\]|\\.)*"/g, '""');
    if (row && /(^|[ ={])-($|[ }])/.test(rest)) out.add("missing");
    if (row && given.size) for (const m of rest.matchAll(/(?:^| )([^ {}=]+)=/g)) if (given.has(m[1]!.split(".").pop()!)) out.add("except");
    if (/(^|[ =[{])\?($|[\] }{])/.test(rest)) out.add("unknown");
  }
  return out;
}

/** Consigne pour un modele qui LIT un arbre v2 : une phrase, et seulement les regles de `text` qui ne se devinent pas. Sans
 *  texte : toutes les regles, et une demonstration. */
export function treeV2Guide(text?: string): string {
  const used = text === undefined ? null : features(text);
  const out = GUIDE.filter(([k]) => !used || used.has(k)).map(([, x]) => x);
  if (!used) out.push("Example, " + JSON.stringify(DEMO) + " is written:\n" + encodeTreeV2(DEMO));
  return out.join("\n");
}
