// node ask.mjs <modele.gguf> <taches.json> <sortie.jsonl> [threads] : pose les questions a un modele local, sans hasard.
// Demande node-llama-cpp : npm install --prefix scripts/tree_v2_bench --no-save node-llama-cpp@3.22.5
// Une tache deja dans la sortie n'est pas reposee. Le document n'est lu qu'une fois pour toutes ses questions.
import fs from "node:fs";
import { getLlama, resolveChatWrapper, TokenBias } from "node-llama-cpp";

const [, , modelPath, tasksPath, outPath, threads = "4"] = process.argv;
const old = fs.existsSync(outPath) ? fs.readFileSync(outPath, "utf8").split("\n").filter(Boolean) : [];
const done = new Set(old.map((l) => JSON.parse(l).id));
const llama = await getLlama({ gpu: false, build: "never", logLevel: "error" });
const model = await llama.loadModel({ modelPath });
const context = await model.createContext({ contextSize: 6144, threads: +threads, batchSize: 512 });
const seq = context.getSequence();
const wrapper = resolveChatWrapper(model);
const name = modelPath.split("/").pop();

function prompt(user) {
  const { contextText } = wrapper.generateContextState({ chatHistory: [
    { type: "system", text: "You read data and answer questions about it." },
    { type: "user", text: user },
    { type: "model", response: [""] }] });
  const t = contextText.tokenize(model.tokenizer);
  // Qwen reflechit avant de repondre : une reflexion vide lui fait donner la reponse tout de suite, comme aux autres
  const open = /qwen/i.test(name) && !model.detokenize(t.slice(-12), true).includes("</think>");
  return open ? t.concat(model.tokenize("<think>\n\n</think>\n\n", true)) : t;
}
const options = { temperature: 0 };
if (/gemma-?4/i.test(name)) {                       // meme chose pour Gemma 4 : pas de canal de reflexion
  const bias = new TokenBias(model.tokenizer).set(model.tokenize("<|channel>", true)[0], "never");
  options.tokenBias = () => bias;
}

const out = fs.createWriteStream(outPath, { flags: "a" });
for (const task of JSON.parse(fs.readFileSync(tasksPath, "utf8"))) {
  if (done.has(task.id)) continue;
  const start = Date.now();
  const all = task.q.map((q) => prompt(task.doc + "\n\n" + q));
  let same = 0;                                     // debut commun des questions : le document
  while (same < all[0].length && same < all[1].length && all[0][same] === all[1][same]) same += 1;
  same = Math.max(1, same - 1);
  await seq.adaptStateToTokens(all[0].slice(0, same));
  if (same > seq.nextTokenIndex) await seq.evaluateWithoutGeneratingNewTokens(all[0].slice(seq.nextTokenIndex, same));
  if (seq.needsCheckpoints) await seq.takeCheckpoint();
  const answers = [];
  for (const tokens of all) {
    await seq.adaptStateToTokens(tokens.slice(0, -1));
    const got = [];
    for await (const t of seq.evaluate(tokens.slice(seq.nextTokenIndex), options)) {
      if (model.isEogToken(t)) break;
      got.push(t);
      if (got.length >= task.max || (got.length > 1 && model.detokenize([t]).includes("\n"))) break;
    }
    answers.push(model.detokenize(got).trim());
  }
  out.write(JSON.stringify({ id: task.id, a: answers, ms: Date.now() - start }) + "\n");
}
out.end(() => process.exit(0));
