// node tokens.mjs <tokenizer> : lit des lignes {"t": [textes]}, repond une ligne [nombres de tokens]
import { createRequire } from "node:module";
import readline from "node:readline";

const require = createRequire(import.meta.url);
const which = process.argv[2];
let count;
if (which === "o200k") {
  const t = require("gpt-tokenizer/encoding/o200k_base");
  const plain = { allowedSpecial: new Set(), disallowedSpecial: new Set() };
  count = (s) => t.encode(s, plain).length;
} else if (which === "claude_old") {
  const t = require("@anthropic-ai/tokenizer").getTokenizer();
  count = (s) => t.encode(s.normalize("NFKC"), "all").length;
} else if (which === "llama3") {
  const t = (await import("llama3-tokenizer-js")).default;
  count = (s) => t.encode(s, { bos: false, eos: false }).length;
} else {
  const m = require("@lenml/tokenizer-" + which);
  const t = (m.fromPreTrained ?? m.default.fromPreTrained)();
  count = (s) => t.encode(s, { add_special_tokens: false }).length;
}
process.stdout.write("ready\n");
readline.createInterface({ input: process.stdin, terminal: false }).on("line", (l) =>
  process.stdout.write(JSON.stringify(JSON.parse(l).t.map(count)) + "\n"));
