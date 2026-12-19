#!/usr/bin/env python3
"""
amthe_frameworks.py -- AMTHE autour des outils de LangChain / LangGraph et du
SDK OpenAI Agents (2026-12-06), et de CrewAI (2026-12-18).

Un agent ecrit avec ces cadres appelle des outils. Ici, chaque outil ne
s'execute qu'avec une autorisation AMTHE VERIFIEE : jeton signe par le
serveur pour cette action, cet agent, ce montant et ces arguments exacts,
verifie (`AmtheGuard`) puis consomme avant l'appel. Sinon l'outil ne tourne
pas, et le modele recoit la raison du refus comme resultat de l'outil, pour
continuer autrement.

    import amthego
    from amthe_frameworks import guard_langchain_tool, guard_openai_tool, guard_crewai_tool

    gate = amthego.start("MAY refund_order <=100")   # ou amthe_connect.Connector("agent_support")
    tools = [guard_langchain_tool(t, gate, amount_arg="amount") for t in tools]   # LangChain, LangGraph ToolNode
    agent = Agent(name="support", tools=[guard_openai_tool(refund_order, gate, amount_arg="amount")])
    crew_tool = guard_crewai_tool(refund_order_crewai, gate, amount_arg="amount")  # CrewAI

- Le deuxieme argument est le `gate` de `amthego.start()` ou un `Connector`.

- L'action vaut le nom de l'outil (`action=` pour un autre, `prefix` du
  Connector compris).
- Ferme par defaut : serveur injoignable, jeton invalide -> l'outil ne tourne
  pas (`amthe_indisponible`, `jeton_invalide`).
- `on_deny="message"` (defaut) : le refus devient le resultat de l'outil ;
  `on_deny="raise"` : `ActionDenied` remonte au code appelant.
- Les arguments de l'appel sont lies au jeton (spec 7.8) : le garde les
  re-hache avant d'executer.

Ce module n'importe aucun cadre a son chargement : chaque fonction importe
le sien a l'appel.
"""
import asyncio
import json
from typing import Optional

from amthe_llm_agent import ActionDenied

__all__ = ["guard_langchain_tool", "guard_openai_tool", "guard_crewai_tool", "refusal_text"]


def refusal_text(e: ActionDenied) -> str:
    """Ce que le modele recoit comme resultat de l'outil refuse."""
    from amthe_connect import refusal_message
    return refusal_message(e) + ". The tool was not run."


def _json_args(args: dict) -> dict:
    return json.loads(json.dumps({k: v for k, v in (args or {}).items()}, default=str))


def _connector(gate_or_connector):
    """Le `gate` de amthego.start() ou un amthe_connect.Connector."""
    c = getattr(gate_or_connector, "connector", gate_or_connector)
    if not (hasattr(c, "authorize") and hasattr(c, "_execute") and hasattr(c, "prefix")):
        raise TypeError("expected the gate from amthego.start() or an amthe_connect.Connector")
    return c


def _check(connector, action: str, args: dict, amount_arg: Optional[str]):
    """Jeton, puis garde (verifie et consomme). Leve ActionDenied."""
    cargs = _json_args(args)
    amount = cargs.get(amount_arg) if amount_arg else None
    amount = None if amount is None else str(amount)
    act = f"{connector.prefix}{action}"
    token = connector.authorize(act, amount, cargs)
    connector._execute(token, act, amount, cargs)


def guard_langchain_tool(tool, connector, *, action: Optional[str] = None, amount_arg: Optional[str] = None,
                         on_deny: str = "message"):
    """Un `BaseTool` LangChain (et donc un outil d'un `ToolNode` LangGraph)
    qui ne s'execute qu'apres une autorisation AMTHE verifiee. Meme nom,
    description et schema d'arguments : le modele voit le meme outil."""
    from langchain_core.tools import StructuredTool
    connector = _connector(connector)
    if on_deny not in ("message", "raise"):
        raise ValueError("on_deny vaut 'message' ou 'raise'")
    act = action or tool.name

    def denied(e):
        if on_deny == "raise":
            raise e
        return refusal_text(e)

    def run(**kwargs):
        try:
            _check(connector, act, kwargs, amount_arg)
        except ActionDenied as e:
            return denied(e)
        return tool.invoke(kwargs)

    async def arun(**kwargs):
        try:
            await asyncio.to_thread(_check, connector, act, kwargs, amount_arg)
        except ActionDenied as e:
            return denied(e)
        return await tool.ainvoke(kwargs)

    wrapped = StructuredTool.from_function(func=run, coroutine=arun, name=tool.name, description=tool.description,
                                           args_schema=tool.args_schema, return_direct=tool.return_direct)
    wrapped.metadata = {**(tool.metadata or {}), "amthe_action": f"{connector.prefix}{act}"}
    return wrapped


def guard_openai_tool(tool, connector, *, action: Optional[str] = None, amount_arg: Optional[str] = None,
                      on_deny: str = "message"):
    """Un `FunctionTool` du SDK OpenAI Agents (`@function_tool`) qui ne
    s'execute qu'apres une autorisation AMTHE verifiee. Tout le reste de
    l'outil (schema, garde-fous, delai, approbation) est garde."""
    import dataclasses
    connector = _connector(connector)
    if on_deny not in ("message", "raise"):
        raise ValueError("on_deny vaut 'message' ou 'raise'")
    act = action or tool.name
    inner = tool.on_invoke_tool

    async def on_invoke(ctx, input_json: str):
        try:
            args = json.loads(input_json or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            e = ActionDenied(act, "arguments_illisibles")
            if on_deny == "raise":
                raise e
            return refusal_text(e)
        try:
            await asyncio.to_thread(_check, connector, act, args, amount_arg)
        except ActionDenied as e:
            if on_deny == "raise":
                raise
            return refusal_text(e)
        return await inner(ctx, input_json)

    return dataclasses.replace(tool, on_invoke_tool=on_invoke)


def guard_crewai_tool(tool, connector, *, action: Optional[str] = None, amount_arg: Optional[str] = None,
                      on_deny: str = "message"):
    """Un outil CrewAI (`@tool` ou sous-classe de `BaseTool`) qui ne s'execute
    qu'apres une autorisation AMTHE verifiee. Meme nom, description et schema
    d'arguments : l'agent CrewAI voit le meme outil."""
    from crewai.tools.base_tool import Tool
    connector = _connector(connector)
    if on_deny not in ("message", "raise"):
        raise ValueError("on_deny vaut 'message' ou 'raise'")
    act = action or tool.name

    def run(**kwargs):
        try:
            _check(connector, act, kwargs, amount_arg)
        except ActionDenied as e:
            if on_deny == "raise":
                raise
            return refusal_text(e)
        return tool.run(**kwargs)

    return Tool(name=tool.name, description=tool.description, args_schema=tool.args_schema, func=run,
                result_as_answer=tool.result_as_answer)
