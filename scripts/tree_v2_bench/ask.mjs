// node ask.mjs <modele.gguf> <taches.json> <sortie.jsonl> [threads] : pose les questions a un modele local, sans hasard.
// Demande node-llama-cpp : npm install --prefix scripts/tree_v2_bench --no-save node-llama-cpp@3.22.5
// Une tache deja dans la sortie n'est pas reposee. Le document n'est lu qu'une fois pour toutes ses questions.
// SANS_MEMOIRE=1 : tout est relu pour chaque question. C'est le controle de ce banc : autant de reponses justes, et presque
// toutes les memes. LOT=64 change seulement la taille des calculs, donc les arrondis : un petit modele change aussi d'avis.
import fs from "node:fs";
import { getLlama, HarmonyChatWrapper, resolveChatWrapper, TokenBias } from "node-llama-cpp";

const [, , modelPath, tasksPath, outPath, threads = "4"] = process.argv;
const old = fs.existsSync(outPath) ? fs.readFileSync(outPath, "utf8").split("\n").filter(Boolean) : [];
const done = new Set(old.map((l) => JSON.parse(l).id));
const llama = await getLlama({ gpu: false, build: "never", logLevel: "error" });
const model = await llama.loadModel({ modelPath });
const context = await model.createContext({ contextSize: 6144, threads: +threads, batchSize: +(process.env.LOT ?? 512), swaFullCache: true });
const seq = context.getSequence();
// On ne garde de la lecture precedente que le debut exactement commun. Sans ce `false`, la bibliotheque garde aussi les mots
// communs plus loin, decales : deux textes presque pareils se melangent, et les reponses sont fausses (trouve le 2027-01-02).
const rewind = (tokens) => process.env.SANS_MEMOIRE ? seq.clearHistory() : seq.adaptStateToTokens(tokens, false);
const name = modelPath.split("/").pop();
// gpt-oss est fait pour reflechir avant de repondre, et repond n'importe quoi si on l'en empeche : reflexion courte, non notee
const thinks = /gpt-oss/i.test(name);
const wrapper = thinks ? new HarmonyChatWrapper({ reasoningEffort: "low" }) : resolveChatWrapper(model);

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

/** Ce que le modele ajoute a ces tokens : jusqu'a sa fin, `max` tokens, ou la fin de la ligne. */
async function more(tokens, max, oneLine) {
  await rewind(tokens.slice(0, -1));
  const got = [];
  for await (const t of seq.evaluate(tokens.slice(seq.nextTokenIndex), options)) {
    if (model.isEogToken(t)) break;
    got.push(t);
    if (got.length >= max || (oneLine && got.length > 1 && model.detokenize([t]).includes("\n"))) break;
  }
  return got;
}

const out = fs.createWriteStream(outPath, { flags: "a" });
for (const task of JSON.parse(fs.readFileSync(tasksPath, "utf8"))) {
  if (done.has(task.id)) continue;
  const start = Date.now();
  const all = task.q.map((q) => prompt(task.doc + "\n\n" + q));
  let same = 0;                                     // debut commun des questions : le document
  while (same < all[0].length && same < all[1].length && all[0][same] === all[1][same]) same += 1;
  same = Math.max(1, same - 1);
  await rewind(all[0].slice(0, same));
  if (same > seq.nextTokenIndex) await seq.evaluateWithoutGeneratingNewTokens(all[0].slice(seq.nextTokenIndex, same));
  if (seq.needsCheckpoints) await seq.takeCheckpoint();
  const answers = [];
  for (let tokens of all) {
    if (thinks) {
      const thought = await more(tokens, 800, false);
      tokens = tokens.concat(thought, model.tokenize("<|end|><|start|>assistant<|channel|>final<|message|>", true));
    }
    answers.push(model.detokenize(await more(tokens, task.max, true)).trim());
  }
  out.write(JSON.stringify({ id: task.id, a: answers, ms: Date.now() - start }) + "\n");
}
out.end(() => process.exit(0));
