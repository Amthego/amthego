// Garde TypeScript du test entre langues : node guard.mjs REQUETE_JSON -> verdict.
// REQUETE : {"store": repertoire, "now", "server_key", "token", "op": "run"|"forget"}.
import { AmtheGuard, Unauthorized } from "../../sdk/typescript/dist/src/index.js";

const r = JSON.parse(process.argv[2]);
const g = new AmtheGuard(r.server_key, {
  replayDir: r.store, clock: () => r.now, skew: 5, requireProof: false, requireArgs: false,
});
const t = r.token;
if (r.op === "forget") {
  g.forget(t.agent, t.request_id);
  console.log("forgotten");
} else {
  try {
    await g.run(t, t.action, () => undefined, { agent: t.agent, amount: t.amount });
    console.log("ok");
  } catch (e) {
    if (!(e instanceof Unauthorized)) throw e;
    console.log(e.reason);
  }
}
