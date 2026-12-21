// AMTHE autour des outils de LangChain.js / LangGraph.js, du SDK OpenAI Agents
// (JavaScript) et du SDK Vercel AI : portage de sdk/python/amthe_frameworks.py.
//
// Un agent ecrit avec ces cadres appelle des outils. Ici, chaque outil ne
// s'execute qu'avec une autorisation AMTHE VERIFIEE : jeton signe par le serveur
// pour cette action, cet agent, ce montant et ces arguments exacts, verifie
// puis consomme avant l'appel. Sinon l'outil ne tourne pas, et le modele recoit
// la raison du refus comme resultat de l'outil, pour continuer autrement.
//
//   import { start, guardLangchainTool, guardOpenAITool, guardAiSdkTools } from "amthego";
//   const gate = await start("MAY refund_order <=100");
//   const tools = [guardLangchainTool(refundOrder, gate, { amountArg: "amount" })];   // LangChain, ToolNode LangGraph
//   const agent = new Agent({ name: "support", tools: [guardOpenAITool(refundOrder, gate, { amountArg: "amount" })] });
//   await generateText({ model, tools: guardAiSdkTools({ refund_order: refundOrder }, gate, { amountArg: "amount" }) });
//
// - L'action vaut le nom de l'outil (`action` pour un autre).
// - Ferme par defaut : serveur injoignable, jeton invalide -> l'outil ne tourne
//   pas (`amthe_indisponible`, `jeton_invalide`).
// - `onDeny: "message"` (defaut) : le refus devient le resultat de l'outil ;
//   `onDeny: "raise"` : ActionDenied remonte au code appelant.
// - L'outil recoit la copie JSON des arguments que le jeton fixe.
//
// Ce module n'importe aucun cadre : les outils sont reconnus a leur forme.
import { ActionDenied } from "./agent.js";
import { refusalMessage } from "./quick.js";

/** Ce que les gardes d'outils demandent : `check` de la porte rendue par `start()`. */
export interface ToolChecker {
  check(action: string, args: unknown, amountArg?: string): Promise<Record<string, unknown>>;
}

export interface ToolGuardOptions {
  /** L'action AMTHE (par defaut le nom de l'outil). */
  action?: string;
  /** L'argument qui porte le montant (compte par les plafonds). */
  amountArg?: string;
  /** "message" (defaut) : le refus est le resultat de l'outil ; "raise" : ActionDenied. */
  onDeny?: "message" | "raise";
}

/** Ce que le modele recoit comme resultat de l'outil refuse. */
export function refusalText(e: ActionDenied): string {
  return refusalMessage(e) + ". The tool was not run.";
}

function checker(gate: ToolChecker): ToolChecker {
  if (!gate || typeof gate.check !== "function") throw new TypeError("expected the gate from start()");
  return gate;
}

function onDenyOf(opts: ToolGuardOptions): "message" | "raise" {
  const d = opts.onDeny ?? "message";
  if (d !== "message" && d !== "raise") throw new Error('onDeny is "message" or "raise"');
  return d;
}

/** Verifie l'appel ; rend les arguments fixes par le jeton, ou le texte du refus. */
async function allow(gate: ToolChecker, action: string, args: unknown, opts: ToolGuardOptions,
                     onDeny: "message" | "raise"): Promise<{ args: Record<string, unknown> } | { refused: string }> {
  try {
    return { args: await gate.check(action, args, opts.amountArg) };
  } catch (e) {
    const denied = e instanceof ActionDenied ? e : new ActionDenied(action, `amthe_indisponible:${(e as Error)?.name ?? "Error"}`);
    if (onDeny === "raise") throw denied;
    return { refused: refusalText(denied) };
  }
}

/**
 * Un outil LangChain.js (StructuredTool, DynamicStructuredTool, `tool()`), et
 * donc un outil d'un ToolNode LangGraph.js, qui ne s'execute qu'apres une
 * autorisation AMTHE verifiee. Meme nom, description et schema : le modele voit
 * le meme outil.
 */
export function guardLangchainTool<T extends { name: string; _call: (...a: any[]) => unknown }>(tool: T, gate: ToolChecker, opts: ToolGuardOptions = {}): T {
  const g = checker(gate);
  const onDeny = onDenyOf(opts);
  const action = opts.action ?? tool.name;
  const inner = tool._call;
  // LangChain valide les arguments avec le schema, puis appelle `this._call` :
  // la copie herite de tout l'outil, seul `_call` passe d'abord par AMTHE.
  const wrapped = Object.create(tool) as T & { metadata?: Record<string, unknown> };
  wrapped._call = async (arg: unknown, ...rest: unknown[]) => {
    const r = await allow(g, action, arg, opts, onDeny);
    if ("refused" in r) return r.refused;
    return inner.call(tool, r.args, ...rest);
  };
  wrapped.metadata = { ...((tool as { metadata?: Record<string, unknown> }).metadata ?? {}), amthe_action: action };
  return wrapped;
}

/**
 * Un FunctionTool du SDK OpenAI Agents (`tool({...})` de @openai/agents) qui ne
 * s'execute qu'apres une autorisation AMTHE verifiee. Tout le reste de l'outil
 * (schema, approbation, delai) est garde.
 */
export function guardOpenAITool<T extends { name: string; invoke: (ctx: any, input: string, ...rest: any[]) => Promise<unknown> }>(
  tool: T, gate: ToolChecker, opts: ToolGuardOptions = {}): T {
  const g = checker(gate);
  const onDeny = onDenyOf(opts);
  const action = opts.action ?? tool.name;
  const inner = tool.invoke;
  return {
    ...tool,
    invoke: async (ctx: unknown, input: string, ...rest: unknown[]) => {
      let args: unknown;
      try {
        args = JSON.parse(input || "{}");
        if (args === null || typeof args !== "object" || Array.isArray(args)) throw new Error();
      } catch {
        const e = new ActionDenied(action, "arguments_illisibles");
        if (onDeny === "raise") throw e;
        return refusalText(e);
      }
      const r = await allow(g, action, args, opts, onDeny);
      if ("refused" in r) return r.refused;
      // Les arguments fixes par le jeton, tels quels.
      return inner.call(tool, ctx, JSON.stringify(r.args), ...rest);
    },
  };
}

/**
 * Un outil du SDK Vercel AI (`tool({ description, inputSchema, execute })`) qui
 * ne s'execute qu'apres une autorisation AMTHE verifiee. `opts.action` est
 * requis (un outil du SDK AI n'a pas de nom : c'est sa cle dans `tools`) ;
 * `guardAiSdkTools` le prend de la cle.
 */
export function guardAiSdkTool<T extends { execute?: (input: any, options?: any) => unknown; [k: string]: unknown }>(
  tool: T, gate: ToolChecker, opts: ToolGuardOptions & { action: string }): T {
  const g = checker(gate);
  const onDeny = onDenyOf(opts);
  if (!opts.action) throw new Error("guardAiSdkTool: action is required (the tool's key in `tools`)");
  const inner = tool.execute;
  if (typeof inner !== "function") throw new Error(`guardAiSdkTool: the tool ${opts.action} has no execute (nothing to guard)`);
  return {
    ...tool,
    execute: async (input: unknown, options: unknown) => {
      const r = await allow(g, opts.action, input, opts, onDeny);
      if ("refused" in r) return r.refused;
      return inner.call(tool, r.args, options);
    },
  };
}

/** Tous les outils d'un `tools` du SDK Vercel AI ; l'action de chacun est sa cle. */
export function guardAiSdkTools<T extends Record<string, { execute?: (input: any, options?: any) => unknown; [k: string]: unknown }>>(
  tools: T, gate: ToolChecker, opts: Omit<ToolGuardOptions, "action"> & { amountArgs?: Record<string, string> } = {}): T {
  const out: Record<string, unknown> = {};
  for (const [name, t] of Object.entries(tools)) {
    out[name] = typeof t.execute === "function"
      ? guardAiSdkTool(t, gate, { ...opts, action: name, amountArg: opts.amountArgs?.[name] ?? opts.amountArg })
      : t;
  }
  return out as T;
}
