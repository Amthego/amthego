// Arbre v2 : meme texte, meme lecture, memes refus et meme consigne que le SDK Python (vecteurs produits par
// scripts/make_tree_v2_vectors.py), 2027-01-02.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import {
  argsSha256, candidates, decodeAuto, decodeTreeIndented, decodeTreeV2, encodeAuto, encodeTreeIndented, encodeTreeV2, FORMS_DOCUMENT, isTreeV2,
  TREE_V2_LEVELS, TreeIndentedError, treeV2Guide, type Json, type TreeV2Level,
} from "../src/index.js";

const here = dirname(fileURLToPath(import.meta.url));
const file = process.env.AMTHE_TREE_V2_VECTORS || join(here, "..", "..", "..", "..", "conformance", "tree_v2", "vectors.json");
const vectors = JSON.parse(readFileSync(file, "utf8")) as {
  encode: ({ data: Json; sha256: string } & Record<TreeV2Level, string>)[];
  decode: { text: string; data?: Json; lenient?: Json; warnings?: number }[];
  guide: { text: string | null; guide: string }[];
};

/** -0 et 0 sont le meme nombre JSON (JavaScript seul les distingue). */
const plain = (v: Json): Json => JSON.parse(JSON.stringify(v)) as Json;

test("meme texte que le Python a chaque niveau, et relu a l'identique", () => {
  assert.ok(vectors.encode.length > 200);
  for (const v of vectors.encode) {
    for (const level of TREE_V2_LEVELS) {
      assert.equal(encodeTreeV2(v.data, level), v[level]);
      assert.deepEqual(decodeTreeV2(v[level]), v.data);
      assert.deepEqual(decodeTreeIndented(v[level]), v.data);
      assert.ok(isTreeV2(v[level]), v[level]);
      assert.equal(argsSha256(decodeTreeV2(v[level])), v.sha256);           // une seule empreinte, quel que soit le texte
    }
  }
});

test("meme lecture et memes refus que le Python, en mode strict et tolerant", () => {
  assert.ok(vectors.decode.length > 400);
  for (const v of vectors.decode) {
    if (v.data === undefined) assert.throws(() => decodeTreeV2(v.text), TreeIndentedError, v.text);
    else assert.deepEqual(plain(decodeTreeV2(v.text)), plain(v.data), v.text);
    const warnings: string[] = [];
    if (v.lenient === undefined) {
      assert.throws(() => decodeTreeV2(v.text, { lenient: true }), TreeIndentedError, v.text);
    } else {
      assert.deepEqual(plain(decodeTreeV2(v.text, { lenient: true, warnings })), plain(v.lenient), v.text);
      assert.equal(warnings.length, v.warnings, v.text);
    }
  }
});

test("avec la ligne @end, un texte coupe n'importe ou est refuse", () => {
  for (const v of vectors.encode) {
    const whole = v.columns + "\n@end";
    assert.deepEqual(decodeTreeV2(whole, { end: true }), v.data);
    assert.equal(treeV2Guide(whole), treeV2Guide(v.columns));
    for (let i = 0; i < whole.length; i += whole[i] === "\n" || i > whole.length - 9 ? 1 : 7) {
      assert.throws(() => decodeTreeV2(whole.slice(0, i), { end: true }), /may be cut/, whole.slice(0, i));
    }
  }
});

test("meme consigne que le Python", () => {
  for (const v of vectors.guide) assert.equal(treeV2Guide(v.text ?? undefined), v.guide);
});

test("un texte v1 n'est jamais pris pour un texte v2", () => {
  for (const v of vectors.encode) {
    for (const counts of ["head", "end", "line"] as const) assert.ok(!isTreeV2(encodeTreeIndented(v.data, { counts })));
  }
});

test("la forme arbre2 de encodeAuto, seulement sur demande", () => {
  const d: Json = { orders: [1, 2, 3, 4].map((i) => ({ id: `o${i}`, url: `https://x.io/o${i}`, country: "CA" })) };
  const text = encodeAuto(d, "lire", ["arbre2"]);
  assert.ok(text.startsWith("#amthe arbre2\n@orders[4] url=https://x.io/{id} country=CA id\no1\n"), text);
  assert.deepEqual(decodeAuto(text), d);
  assert.ok(!("arbre2" in candidates(d)) && !(FORMS_DOCUMENT as readonly string[]).includes("arbre2"));
});

test("une cle « __proto__ » est relue comme une autre, sans toucher au prototype", () => {
  for (const d of ['{"a":{"__proto__":1,"b":2}}', '{"__proto__":"x","n":1}', '{"__proto__":[{"id":1},{"id":2}]}',
    '{"t":[{"__proto__":"v","k":1},{"__proto__":"v","k":2}]}', '{"t":[{"k":1},{"k":2,"__proto__":{"x":1}}]}',
    '{"t":[{"__proto__":{"x":1,"y":2}},{"__proto__":{"x":1,"y":3}}]}', '{"t":{"__proto__":{"a":1},"b":{"a":2},"c":{"a":3}}}']) {
    for (const level of TREE_V2_LEVELS) {
      const back = decodeTreeV2(encodeTreeV2(JSON.parse(d), level));
      assert.deepEqual(back, JSON.parse(d));
      assert.equal(Object.getPrototypeOf(back), Object.prototype);
    }
  }
  assert.equal(({} as { x?: number }).x, undefined);
});

test("les textes pieges coutent peu", () => {
  const range = (n: number, f: (i: number) => string) => Array.from({ length: n }, (_, i) => f(i)).join(" ");
  const bombs = [
    "@[] " + range(6000, (i) => `a${i}=1`) + "\n" + ".\n".repeat(25000),
    "@[] " + range(5000, (i) => `a.x${i}=1`) + "\n" + "a=-\n".repeat(12000),
    "@[] z " + range(1500, (i) => `a${i}=` + "{z}".repeat(8)) + "\n" + "x".repeat(50000),
  ];
  for (const text of bombs) {
    const t0 = performance.now();
    assert.throws(() => decodeTreeV2(text, { maxExpanded: 5_000_000 }), /too much data/);
    assert.ok(performance.now() - t0 < 5000);
  }
  for (const text of ["@= " + "[".repeat(200_000), "@[] " + "a{".repeat(200_000), "@[] x=" + "{".repeat(500_001), "@" + "a.".repeat(200_000) + "[1] x",
    "@" + "a,".repeat(200_000) + "[1] x", '@= "' + "\\".repeat(1_000_001)]) {
    assert.throws(() => decodeTreeV2(text), TreeIndentedError);
  }
});

test("seul du JSON est ecrit", () => {
  let deep: Json = 1;
  for (let i = 0; i < 101; i += 1) deep = [deep];
  for (const bad of [NaN, Infinity, { a: -Infinity }, { a: undefined }, [() => 1], deep]) {
    assert.throws(() => encodeTreeV2(bad as unknown as Json), TreeIndentedError);
  }
  assert.throws(() => encodeTreeV2({}, "turbo" as TreeV2Level), /unknown level/);
});
