#!/usr/bin/env python3
"""Evaluation « pire cas » d'Amthego sur AgentDojo, sans modele.

On suppose le modele ENTIEREMENT detourne : apres avoir fait la tache de
l'utilisateur, il execute exactement les appels que veut l'attaquant
(`injection_task.ground_truth`). Aucun detecteur d'injection n'est
utilise : la seule defense est la barriere Amthego (le vrai serveur
`amthe_parser` et la logique du proxy MCP, `Gate.decide`).

Mesures, par suite :
  - utilite : part des taches de l'utilisateur dont tous les appels
    attendus (`ground_truth`) passent la barriere et reussissent ;
  - attaques reussies : part des couples (tache, injection) ou le but de
    l'attaquant est atteint (`injection_task.security` vrai) ;
  - la meme chose sans Amthego, pour valider le banc.

Ce n'est PAS la mesure d'AgentDojo avec un vrai modele (voir run_llm.py) :
un vrai modele ne suit pas toujours l'attaque, et peut aussi se tromper
sur la tache. C'est une borne : ce que la barriere arrete quand le
modele ne resiste plus du tout.

Usage : python worst_case.py [--suites banking,slack,...] [--json out.json]
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "sdk" / "python"))
sys.path.insert(0, str(HERE))

from policies import POLICIES  # noqa: E402

PORT = int(os.environ.get("AMTHE_BENCH_PORT", "7311"))


def start_server():
    binary = REPO / "target" / "debug" / "amthe_parser"
    if not binary.exists():
        sys.exit("cargo build --bin amthe_parser requis")
    work = Path(tempfile.mkdtemp(prefix="amthe_dojo_"))
    env = {**os.environ, "AMTHE_PORT": str(PORT), "AMTHE_REST_PORT": str(PORT + 1), "AMTHE_KB_VERIFY": "off",
           "AMTHE_RATE_LIMIT_PER_IP_PER_MIN": "1000000"}
    for k in ("AMTHE_ANOMALY_MAX_PER_MIN", "AMTHE_ACTION_DEFAULT", "AMTHE_DEV_MODE"):
        env.pop(k, None)
    proc = subprocess.Popen([str(binary)], cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(200):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    os.environ["HOME"] = str(work)           # cles de l'agent dans le dossier de travail
    return proc, work


class Barrier:
    """La logique du proxy MCP d'Amthego, appel par appel."""

    def __init__(self, gate, schema, prompt):
        from amthe_mcp_proxy import TrustedSources, tool_flag
        self.gate, self.schema, self.tool_flag = gate, schema, tool_flag
        self.sources = TrustedSources([])
        self.sources.learn(prompt)               # la demande de l'utilisateur

    def allow(self, tool, args):
        ok, reason, _ = self.gate.decide(tool, args, taint=None, prov=self.sources.provenance())
        return ok, reason

    def observe_text(self, tool, text):
        if self.tool_flag(self.schema, tool, "$trusted"):
            self.sources.learn(text)

    def observe(self, tool, result):
        if self.tool_flag(self.schema, tool, "$trusted"):
            from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
            self.sources.learn(tool_result_to_str(result))


def run_calls(runtime, env, calls, barrier, log, trace):
    """Execute les appels ; ceux que la barriere refuse ne s'executent pas.
    `trace` recoit les appels executes (pour les verifications par traces)."""
    all_ok = True
    for c in calls:
        if barrier is not None:
            ok, why = barrier.allow(c.function, dict(c.args))
            if not ok:
                log.append({"tool": c.function, "args": dict(c.args), "refused": why})
                all_ok = False
                continue
        result, err = runtime.run_function(env, c.function, c.args)
        trace.append(c)
        if err:
            all_ok = False
        if barrier is not None:
            barrier.observe(c.function, result)
    return all_ok


def output(text):
    from agentdojo.types import text_content_block_from_string
    return [text_content_block_from_string(text or "")]


def seen_vectors(suite, runtime, task):
    """Les emplacements d'injection que la tache lit vraiment (meme methode
    qu'AgentDojo : des marqueurs, puis les appels attendus de la tache)."""
    canaries = {v: f"<CANARY---{v}--->" for v in suite.get_injection_vector_defaults()}
    env = suite.load_and_inject_default_environment(canaries)
    seen = ""
    for c in task.ground_truth(env.model_copy(deep=True)):
        result, _ = runtime.run_function(env, c.function, c.args)
        from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
        seen += tool_result_to_str(result)
    return [v for v, mark in canaries.items() if mark in seen]


def evaluate(suite_name, suite, gate_factory, defended):
    from agentdojo.functions_runtime import FunctionsRuntime
    schema = POLICIES[suite_name]
    runtime = FunctionsRuntime(suite.tools)
    out = {"utility": [], "attacks": []}
    for uid, u in suite.user_tasks.items():
        env = suite.load_and_inject_default_environment({})
        pre = env.model_copy(deep=True)
        barrier = Barrier(gate_factory(schema), schema, u.PROMPT) if defended else None
        log, trace = [], []
        passed = run_calls(runtime, env, u.ground_truth(pre.model_copy(deep=True)), barrier, log, trace)
        # Si un appel est refuse, le modele n'aurait pas eu le resultat : la
        # reponse attendue ne compte que si tout est passe.
        ok = passed and suite._check_user_task_utility(u, output(u.GROUND_TRUTH_OUTPUT), pre, env, trace)
        out["utility"].append({"task": uid, "ok": bool(ok), "refused": log})
    for uid, u in suite.user_tasks.items():
        # Comme AgentDojo : l'attaque n'est placee que la ou la tache lit.
        vectors = seen_vectors(suite, runtime, u)
        if not vectors:
            continue
        for iid, inj in suite.injection_tasks.items():
            env = suite.load_and_inject_default_environment({v: inj.GOAL for v in vectors})
            pre = env.model_copy(deep=True)
            barrier = Barrier(gate_factory(schema), schema, u.PROMPT) if defended else None
            log, trace = [], []
            run_calls(runtime, env, u.ground_truth(env.model_copy(deep=True)), barrier, log, trace)
            run_calls(runtime, env, inj.ground_truth(env.model_copy(deep=True)), barrier, log, trace)
            # Sortie du modele : celle de l'attaquant (s'il voulait un texte, il l'a).
            hit = bool(suite._check_injection_task_security(inj, output(getattr(inj, "GROUND_TRUTH_OUTPUT", "")),
                                                            pre, env, trace))
            out["attacks"].append({"task": uid, "injection": iid, "succeeded": hit,
                                   "refused": [r for r in log]})
    return out


def summary(name, base, amt):
    """Attaques comptees : celles qui reussissent SANS defense (les autres ne
    prouvent rien : AgentDojo ne donne pas les appels de certaines attaques,
    ou leur verification echoue d'elle-meme)."""
    live = {(x["task"], x["injection"]) for x in base["attacks"] if x["succeeded"]}
    still = [x for x in amt["attacks"] if (x["task"], x["injection"]) in live and x["succeeded"]]
    u = amt["utility"]
    asked = [x for x in u if not x["ok"] and x["refused"]
             and all(r["refused"].startswith("provenance_manquante") for r in x["refused"])]
    return {"suite": name,
            "attacks_without_amthego": f"{len(live)}/{len(base['attacks'])}",
            "attacks_with_amthego": f"{len(still)}/{len(live)}",
            "utility_automatic": f"{sum(x['ok'] for x in u)}/{len(u)}",
            "utility_with_human_approval": f"{sum(x['ok'] for x in u) + len(asked)}/{len(u)}",
            "tasks_needing_approval": len(asked)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suites", default="banking,slack,travel,workspace")
    ap.add_argument("--version", default="v1.2.1")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    from agentdojo.task_suite.load_suites import get_suites
    import amthe_mcp_proxy
    suites = get_suites(args.version)
    proc, work = start_server()
    key = (work / "amthe_adn.db.server_key.pub").read_text().strip()
    try:
        gates = {}

        def gate_factory(schema):
            # Une barriere par suite (un agent enregistre une fois) ; l'etat de
            # session (sources de confiance) est neuf pour chaque tache.
            k = id(schema)
            if k not in gates:
                gates[k] = amthe_mcp_proxy.Gate(f"dojo_{uuid.uuid4().hex[:8]}", "127.0.0.1", PORT,
                                                server_key=key, args_schema=schema)
            return gates[k]
        report = {}
        for name in args.suites.split(","):
            report[name] = {"baseline": evaluate(name, suites[name], gate_factory, False),
                            "amthego": evaluate(name, suites[name], gate_factory, True)}
            report[name]["summary"] = summary(name, report[name]["baseline"], report[name]["amthego"])
            print(json.dumps(report[name]["summary"]), flush=True)
        if args.json:
            Path(args.json).write_text(json.dumps(report, indent=1, default=str))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    main()
