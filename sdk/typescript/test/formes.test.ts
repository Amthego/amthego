// Formes specialisees : meme texte, meme lecture et memes refus que le SDK
// Python (vecteurs produits par scripts/make_formes_vectors.py), 2026-12-21.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { ENCODERS, DECODERS, diff, apply, CompactError, type Forme, type Json } from "../src/index.js";

const here = dirname(fileURLToPath(import.meta.url));
type Outcome = { json?: string; error?: boolean };
const v = JSON.parse(readFileSync(join(here, "..", "..", "test", "formes_vectors.json"), "utf8")) as {
  encode: { data: Json; forms: Partial<Record<Forme, ({ text: string } & Outcome) | null>> }[];
  decode: ({ form: Forme; text: string } & Outcome)[];
  diff: { old: Json; new: Json; ops: string; result: string }[];
  apply: ({ doc: Json; ops: Json[] } & Outcome)[];
};

function expect(name: string, fn: () => Json, want: Outcome): void {
  if (want.error) {
    assert.throws(fn, CompactError, name);
    return;
  }
  let got: Json;
  try {
    got = fn();
  } catch (e) {
    assert.fail(`${name} : refuse (${(e as Error).message}), Python lit ${want.json}`);
  }
  assert.equal(JSON.stringify(got), want.json, name);
}

test(`ecriture et relecture : ${v.encode.length} documents dans les 8 formes`, () => {
  let n = 0;
  for (const [k, e] of v.encode.entries()) {
    for (const [form, want] of Object.entries(e.forms) as [Forme, ({ text: string } & Outcome) | null][]) {
      const name = `document ${k}, ${form}`;
      if (want === null) {
        assert.throws(() => ENCODERS[form](e.data), CompactError, `${name} : Python refuse`);
        continue;
      }
      assert.equal(ENCODERS[form](e.data), want.text, name);
      expect(`${name} relu`, () => DECODERS[form](want.text), want);
      n += 1;
    }
  }
  assert.ok(n > 1000, `${n} encodages seulement`);
});

test(`lecture de ${v.decode.length} textes abimes ou ecrits a la main`, () => {
  for (const [k, d] of v.decode.entries()) expect(`texte ${k} (${d.form}) ${JSON.stringify(d.text).slice(0, 80)}`, () => DECODERS[d.form](d.text), d);
});

test(`diff puis apply : ${v.diff.length} paires`, () => {
  for (const [k, d] of v.diff.entries()) {
    const ops = diff(d.old, d.new);
    assert.equal(JSON.stringify(ops), d.ops, `paire ${k}`);
    assert.equal(JSON.stringify(apply(d.old, ops)), d.result, `paire ${k} appliquee`);
  }
});

test(`apply : ${v.apply.length} listes d'operations, valides ou non`, () => {
  for (const [k, a] of v.apply.entries()) expect(`liste ${k} ${JSON.stringify(a.ops).slice(0, 100)}`, () => apply(a.doc, a.ops), a);
});

test("apply ne touche pas au document de depart, ni au prototype", () => {
  const doc = { a: [1, 2] };
  const out = apply(doc, [{ op: "add", path: "/a/-", value: 3 }, { op: "add", path: "/__proto__", value: { x: 1 } }]);
  assert.deepEqual(doc, { a: [1, 2] });
  assert.equal(JSON.stringify(out), '{"a":[1,2,3],"__proto__":{"x":1}}');
  assert.equal(({} as { x?: number }).x, undefined);
});
