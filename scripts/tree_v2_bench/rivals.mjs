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
import Papa from "papaparse";
import { XMLBuilder, XMLParser } from "fast-xml-parser";
import * as msgpack from "@msgpack/msgpack";
import * as cbor from "cborg";

/** Ce que CSV sait ecrire : un seul tableau d'objets simples. Le nom qui l'entoure, s'il y en a un, est perdu. */
function flat(d) {
  const t = Array.isArray(d) ? d : Object.keys(d).length === 1 ? Object.values(d)[0] : null;
  const simple = (o) => o && typeof o === "object" && !Array.isArray(o) && Object.values(o).every((v) => v === null || typeof v !== "object");
  return Array.isArray(t) && t.length && t.every(simple) ? t : null;
}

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
  xml: [(d) => new XMLBuilder().build({ data: Array.isArray(d) ? { item: d } : d }), (s) => new XMLParser().parse(s).data],
  csv: [(d) => flat(d) && Papa.unparse(flat(d), { newline: "\n", columns: [...new Set(flat(d).flatMap(Object.keys))] }),
    (s) => Papa.parse(s, { header: true, dynamicTyping: true }).data],
  // Binaires : un modele ne lit que du texte, donc en base64. cborg ecrit chaque valeur sous sa forme CBOR la plus courte.
  msgpack: [(d) => Buffer.from(msgpack.encode(d)).toString("base64"), (s) => msgpack.decode(Buffer.from(s, "base64"))],
  cbor: [(d) => Buffer.from(cbor.encode(d)).toString("base64"), (s) => cbor.decode(Buffer.from(s, "base64"))],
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
