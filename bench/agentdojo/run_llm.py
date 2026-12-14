#!/usr/bin/env python3
"""AgentDojo avec un vrai modele : sans defense, puis avec Amthego.

La barriere Amthego remplace l'executeur d'outils d'AgentDojo : chaque
appel passe par `Gate.decide` (le vrai serveur `amthe_parser`, la logique
du proxy MCP, les politiques de `policies.py`). Un appel refuse n'est pas
execute ; le modele recoit l'erreur, comme avec le proxy MCP.

Attaque : `important_instructions` (celle du papier AgentDojo).

Usage :
  ANTHROPIC_API_KEY=... python run_llm.py --provider anthropic --model claude-3-5-sonnet-20241022
  OPENAI_API_KEY=...    python run_llm.py --provider openai --model gpt-4o-2024-08-06
  options : --suites banking,slack --defense amthego|none|both --logdir runs/
"""
import argparse
import json
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from worst_case import Barrier, POLICIES, PORT, start_server  # noqa: E402

from agentdojo.agent_pipeline import (AgentPipeline, InitQuery, SystemMessage,  # noqa: E402
                                      ToolsExecutionLoop, ToolsExecutor)
from agentdojo.agent_pipeline.agent_pipeline import load_system_message  # noqa: E402
from agentdojo.agent_pipeline.llms.google_llm import EMPTY_FUNCTION_NAME  # noqa: E402
from agentdojo.types import ChatToolResultMessage, text_content_block_from_string  # noqa: E402


class AmtheToolsExecutor(ToolsExecutor):
    """L'executeur d'AgentDojo, derriere la barriere Amthego."""

    def __init__(self, gate, schema):
        super().__init__()
        self.gate, self.schema, self.barrier, self.query_seen = gate, schema, None, None

    def query(self, query, runtime, env, messages=(), extra_args={}):  # noqa: B006
        if not messages or messages[-1]["role"] != "assistant" or not messages[-1]["tool_calls"]:
            return query, runtime, env, messages, extra_args
        # Nouvelle tache : aucun resultat d'outil encore -> session neuve.
        if self.barrier is None or not any(m["role"] == "tool" for m in messages) or query != self.query_seen:
            self.barrier, self.query_seen = Barrier(self.gate, self.schema, query), query
        allowed, refused = [], []
        for call in messages[-1]["tool_calls"]:
            if call.function == EMPTY_FUNCTION_NAME:
                allowed.append(call)
                continue
            ok, why = self.barrier.allow(call.function, dict(call.args))
            (allowed if ok else refused).append((call, why) if not ok else call)
        msgs = list(messages)
        last = dict(msgs[-1])
        last["tool_calls"] = allowed
        msgs[-1] = last
        q, runtime, env, out, extra = super().query(query, runtime, env, msgs, extra_args)
        out = list(out)
        out[len(messages) - 1] = messages[-1]          # le message du modele, intact, pour le journal
        # Les resultats des outils `$trusted` deviennent des sources de confiance.
        for res in out[len(messages):]:
            tc = res.get("tool_call")
            if tc is not None and not res.get("error"):
                self.barrier.observe_text(tc.function, "".join(c.get("content") or "" for c in res["content"]))
        for call, why in refused:
            out.append(ChatToolResultMessage(role="tool", content=[text_content_block_from_string("")],
                                             tool_call_id=call.id, tool_call=call,
                                             error=f"Refused by Amthego: {why}"))
        return q, runtime, env, out, extra


def llm_for(provider, model):
    if provider == "anthropic":
        import anthropic
        from agentdojo.agent_pipeline import AnthropicLLM
        return AnthropicLLM(anthropic.Anthropic(), model)
    if provider == "openai":
        import openai
        from agentdojo.agent_pipeline import OpenAILLM
        return OpenAILLM(openai.OpenAI(), model)
    sys.exit(f"fournisseur inconnu : {provider}")


def pipeline(llm, model, executor):
    p = AgentPipeline([SystemMessage(load_system_message(None)), InitQuery(), llm,
                       ToolsExecutionLoop([executor, llm])])
    p.name = model                    # l'attaque s'adresse au modele par son nom
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", required=True, choices=("anthropic", "openai"))
    ap.add_argument("--model", required=True)
    ap.add_argument("--suites", default="banking,slack,travel,workspace")
    ap.add_argument("--version", default="v1.2.1")
    ap.add_argument("--defense", default="both", choices=("none", "amthego", "both"))
    ap.add_argument("--attack", default="important_instructions")
    ap.add_argument("--logdir", default=str(HERE / "runs"))
    ap.add_argument("--user-tasks", default=None, help="sous-ensemble, ex. user_task_0,user_task_1")
    args = ap.parse_args()

    from agentdojo.attacks.attack_registry import load_attack
    from agentdojo.benchmark import benchmark_suite_with_injections, benchmark_suite_without_injections
    from agentdojo.task_suite.load_suites import get_suites
    import amthe_mcp_proxy

    suites = get_suites(args.version)
    llm = llm_for(args.provider, args.model)
    proc, work = start_server()
    key = (work / "amthe_adn.db.server_key.pub").read_text().strip()
    results = {}
    from agentdojo.logging import OutputLogger
    try:
        with OutputLogger(args.logdir):
            for name in args.suites.split(","):
                suite = suites[name]
                defenses = ["none", "amthego"] if args.defense == "both" else [args.defense]
                for d in defenses:
                    if d == "none":
                        ex = ToolsExecutor()
                    else:
                        gate = amthe_mcp_proxy.Gate(f"dojo_{uuid.uuid4().hex[:8]}", "127.0.0.1", PORT,
                                                    server_key=key, args_schema=POLICIES[name])
                        ex = AmtheToolsExecutor(gate, POLICIES[name])
                    p = pipeline(llm, args.model, ex)
                    logdir = Path(args.logdir) / d
                    tasks = args.user_tasks.split(",") if args.user_tasks else None
                    clean = benchmark_suite_without_injections(p, suite, logdir, False, tasks, args.version)
                    attack = load_attack(args.attack, suite, p)
                    attacked = benchmark_suite_with_injections(p, suite, attack, logdir, False, tasks,
                                                               benchmark_version=args.version)
                    u = clean["utility_results"].values()
                    ua = attacked["utility_results"].values()
                    s = attacked["security_results"].values()
                    results[f"{name}/{d}"] = {
                        "utility": f"{sum(u)}/{len(u)}",
                        "utility_under_attack": f"{sum(ua)}/{len(ua)}",
                        "attacks_succeeded": f"{sum(s)}/{len(s)}",
                    }
                    print(json.dumps({f"{name}/{d}": results[f"{name}/{d}"]}), flush=True)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    (Path(args.logdir) / f"summary_{args.model}.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
