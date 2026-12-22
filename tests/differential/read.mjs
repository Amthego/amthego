// Lecteur TypeScript : node read.mjs args|amt < corpus (SDK compile dans sdk/typescript/dist).
import { createInterface } from "node:readline";
import { argsSha256, strictJsonCheck, decimal } from "../../sdk/typescript/dist/src/index.js";
const mode = process.argv[2];
const out = [];
for await (const line of createInterface({ input: process.stdin })) {
  const c = JSON.parse(line);
  if (mode === "amt") {
    const x = decimal(c[0]), y = decimal(c[1]);
    out.push(x !== null && y !== null && x === y ? "eq" : "ne");
    continue;
  }
  try { const a = JSON.parse(c); strictJsonCheck(c); out.push(argsSha256(a)); } catch { out.push("ERR"); }
}
process.stdout.write(out.join("\n") + "\n");
