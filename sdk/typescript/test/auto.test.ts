// AMTHE polymorphe : meme choix de forme, meme texte, meme lecture et memes
// refus que le SDK Python (vecteurs de scripts/make_auto_vectors.py), 2026-12-21.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import {
  candidates, chooseFormat, dataKind, decodeAuto, encodeAuto, estimateTokens, CompactError, FORMS_RELATIONS, FORMS_DOCUMENT,
  encodeStrict, decodeStrict, encodeObjects, decodeObjects, encodeTree, decodeTree, encodeFull, decodeFull,
  type Form, type Json, type Task,
} from "../src/index.js";

const here = dirname(fileURLToPath(import.meta.url));
type Chosen = { form?: Form; text?: string; tokens?: Record<string, number>; fiabilite?: Record<string, number>; error?: boolean };
const v = JSON.parse(readFileSync(join(here, "..", "..", "test", "auto_vectors.json"), "utf8")) as {
  docs: { data: Json; kind: string; candidates: Record<string, string>; auto: Record<string, Chosen> }[];
  decode: { text: string; json?: string; error?: boolean }[];
};
const ALL = [...FORMS_RELATIONS, ...FORMS_DOCUMENT] as Form[];

test(`formes sans perte de ${v.docs.length} documents`, () => {
  for (const [k, e] of v.docs.entries()) {
    assert.deepEqual(candidates(e.data, ALL), e.candidates, `document ${k}`);
    assert.equal(dataKind(e.data), e.kind, `document ${k} : sorte`);
  }
});

test("choix de la forme : sans tache, pour lire, pour ecrire", () => {
  let n = 0;
  for (const [k, e] of v.docs.entries()) {
    for (const [t, want] of Object.entries(e.auto)) {
      const task = t === "None" ? null : (t as Task);
      const name = `document ${k}, tache ${t}`;
      if (want.error) {
        assert.throws(() => chooseFormat(e.data, task), CompactError, name);
        continue;
      }
      const [form, text, detail] = chooseFormat(e.data, task);
      assert.equal(form, want.form, name);
      assert.equal(text, want.text, name);
      assert.deepEqual(detail.tokens, want.tokens, `${name} : tokens`);
      assert.deepEqual(detail.fiabilite, want.fiabilite, `${name} : fiabilite`);
      assert.equal(encodeAuto(e.data, task), `#amthe ${form}\n${text}`, name);
      n += 1;
    }
  }
  assert.ok(n > 1000, `${n} choix seulement`);
});

test(`decodeAuto sur ${v.decode.length} textes abimes ou ecrits a la main`, () => {
  for (const [k, d] of v.decode.entries()) {
    const name = `texte ${k} : ${JSON.stringify(d.text.slice(0, 80))}`;
    if (d.error) {
      assert.throws(() => decodeAuto(d.text), CompactError, name);
      continue;
    }
    let got: Json;
    try {
      got = decodeAuto(d.text);
    } catch (e) {
      assert.fail(`${name} : refuse (${(e as Error).message}), Python lit ${d.json}`);
    }
    assert.equal(JSON.stringify(got), d.json, name);
  }
});

test("allers-retours des formes portees", () => {
  const doc = JSON.parse('{"nom":"Ada","__proto__":{"x":1},"liste":[1,{"a":"b c"},[2]],"texte":"l1\\nl2","vide":{},"?":null}') as Json;
  assert.deepEqual(decodeStrict(encodeStrict(doc)), doc);
  assert.deepEqual(decodeObjects(encodeObjects(doc)), doc);
  assert.equal(Object.getPrototypeOf(decodeStrict(encodeStrict(doc))), Object.prototype);
  const tree = { orders: [{ id: "o1", total: 5, lines: [{ qty: 1 }, { qty: 2 }] }] } as Json;
  assert.equal(encodeTree(tree), 'orders[1]#: total\n  o1 5\nlines[2]^: qty\n  o1 1\n  o1 2');
  assert.deepEqual(decodeTree(encodeTree(tree)), tree);
  const rels = [{ type: "ROLE", subject: "a", object: "x, y" }];
  assert.equal(encodeFull(rels), 'RELATION [type=ROLE, subject=a, object="x, y"]');
  assert.deepEqual(decodeFull(encodeFull(rels)), rels);
  assert.equal(estimateTokens("agent_a !wipe_db >100"), 11);
  assert.throws(() => chooseFormat({ a: 1 }, "parler" as Task), CompactError);
  assert.throws(() => decodeAuto("#amthe inconnue\nx"), CompactError);
});
