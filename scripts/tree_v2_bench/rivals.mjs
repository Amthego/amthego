// node rivals.mjs <documents.json> <sortie.json> : chaque document ecrit par les autres formats, puis relu par eux.
// ok : la valeur relue est strictement egale au document (assert.deepStrictEqual, apres un passage en JSON).
import assert from "node:assert";
import fs from "node:fs";
import * as toon from "@toon-format/toon";
import * as gcf from "@blackwell-systems/gcf";
import * as zon from "zon-format";
import * as tron from "@tron-format/tron";
import tauq from "tauq";
import * as ploon from "ploon";
import * as pakt from "@sriinnu/pakt";
import yaml from "yaml";

const FORMATS = {
  toon: [(d) => toon.encode(d), (s) => toon.decode(s)],
  tron: [(d) => tron.TRON.stringify(d), (s) => tron.TRON.parse(s)],
  zon: [(d) => zon.encode(d), (s) => zon.decode(s)],
  gcf: [(d) => gcf.encodeGeneric(d), (s) => (gcf.decodeGeneric || gcf.decode)(s)],
  tauq: [(d) => tauq.stringify(d), (s) => tauq.parse(s)],
  pakt: [(d) => pakt.compress(JSON.stringify(d), { fromFormat: "json" }).compressed,
    (s) => JSON.parse(pakt.decompress(s, "json").text)],
  ploon: [(d) => ploon.minify(ploon.stringify(d)), (s) => ploon.parse(s)],
  yaml: [(d) => yaml.stringify(d, { lineWidth: 0 }), (s) => yaml.parse(s)],
};
const out = {};
for (const [name, d] of Object.entries(JSON.parse(fs.readFileSync(process.argv[2], "utf8")))) {
  out[name] = {};
  for (const [f, [enc, dec]] of Object.entries(FORMATS)) {
    let t = null;
    let ok = false;
    let err = "";
    try {
      t = await enc(d);
    } catch (e) {
      err = "ecriture : " + String(e.message).slice(0, 80);
    }
    if (t != null) {
      try {
        assert.deepStrictEqual(JSON.parse(JSON.stringify(await dec(t))), JSON.parse(JSON.stringify(d)));
        ok = true;
      } catch (e) {
        err = "lecture : " + String(e.message).slice(0, 80).replace(/\n/g, " ");
      }
    }
    out[name][f] = { t, ok, err };
  }
}
fs.writeFileSync(process.argv[3], JSON.stringify(out));
