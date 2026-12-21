// « __proto__ » est une cle comme une autre (2026-12-21) : elle etait perdue a
// la relecture (o["__proto__"] = v change le prototype de o). Memes resultats
// que le SDK Python, et jamais le prototype commun touche.
import { test } from "node:test";
import assert from "node:assert/strict";
import { treeToRelations, relationsToTree, decode, encode, splitFields } from "../src/index.js";

const proto = Object.prototype;

test("arbre : un champ « __proto__ » survit a l'aller-retour en relations", () => {
  for (const d of ['{"__proto__":"x","n":1}', '{"t":[{"__proto__":"v","k":1}]}', '{"__proto__":[{"id":1},{"id":2}]}']) {
    const back = relationsToTree(treeToRelations(JSON.parse(d), "t1"), "t1");
    assert.equal(JSON.stringify(back), d);
  }
  assert.equal(({} as { n?: number }).n, undefined);
  assert.equal(Object.getPrototypeOf({}), proto);
});

test("AMTHE compact : meme texte et meme lecture qu'en Python avec « __proto__ »", () => {
  assert.equal(JSON.stringify(decode("agent MAY refund __proto__=5 max=3")),
    '[{"type":"PERFORM","subject":"agent","object":"refund","modality":"MAY","__proto__":"5","max":"3"}]');
  const rels = [{ type: "ship", subject: "o1", object: "c1" }, JSON.parse('{"type":"ship","subject":"o2","object":"c2","__proto__":"7"}')];
  const text = encode(rels, { table: true });
  assert.equal(text, "ship[2] subject object __proto__\n  o1 c1 -\n  o2 c2 7");
  assert.equal(JSON.stringify(decode(text)), JSON.stringify(rels));
  assert.equal(JSON.stringify(decode("ship[1]: __proto__:int\n  o1 c1 3")), '[{"type":"ship","subject":"o1","object":"c1","__proto__":"3"}]');
});

test("message du serveur : un champ « __proto__ » est un champ", () => {
  const f = splitFields("a=1, __proto__=x");
  assert.deepEqual(Object.keys(f), ["a", "__proto__"]);
  assert.equal(Object.getPrototypeOf(f), proto);
});
