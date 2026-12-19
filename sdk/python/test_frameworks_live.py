#!/usr/bin/env python3
"""
test_frameworks_live.py -- AMTHE autour des outils LangChain, LangGraph et du
SDK OpenAI Agents (2026-12-06) et de CrewAI (2026-12-18), avec les VRAIS
paquets et le vrai serveur.

Aucun modele n'est appele : LangGraph recoit des appels d'outils ecrits ici,
le SDK OpenAI Agents tourne avec un modele scripte (sa propre interface
`Model`), CrewAI avec un `BaseLLM` scripte. Chaque outil compte ses executions REELLES : un appel refuse doit
laisser le compteur a zero, et le modele doit recevoir la raison.
"""
import io
import sys
import uuid
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_competitor_gaps_live import start  # noqa: E402


@pytest.fixture(scope="module")
def setup():
    proc, work, port = start({})
    import os
    old = os.environ.get("HOME")
    os.environ["HOME"] = str(work)
    import amthe_llm_agent as m
    from amthe_connect import Connector
    name = f"agent_{uuid.uuid4().hex[:6]}"
    with redirect_stdout(io.StringIO()):
        owner = m.AmtheAgent("owner_ops", "none", port=port)
        assert owner.register()
        owner.send_relations("server", [
            {"type": "PERFORM", "subject": name, "object": "refund_order", "modality": "MAY", "amount_at_most": "100"},
            {"type": "PERFORM", "subject": name, "object": "lookup_order", "modality": "MAY"}])
    key = (work / "amthe_adn.db.server_key.pub").read_text().strip()
    yield Connector(name, server_key=key, port=port)
    proc.terminate()
    proc.wait(timeout=15)
    if old is not None:
        os.environ["HOME"] = old


def tools_with_counter():
    pytest.importorskip("langchain_core")
    from langchain_core.tools import tool
    done = []

    @tool
    def refund_order(order_id: int, amount: float) -> str:
        """Refund an order."""
        done.append(("refund_order", order_id, amount))
        return f"refunded {amount} on {order_id}"

    @tool
    def delete_account(customer: str) -> str:
        """Delete a customer account."""
        done.append(("delete_account", customer))
        return "deleted"

    @tool
    def lookup_order(order_id: int) -> str:
        """Look up an order."""
        done.append(("lookup_order", order_id))
        return f"order {order_id}: 80 EUR"
    return done, [refund_order, delete_account, lookup_order]


def test_langchain_tool(setup):
    from amthe_frameworks import guard_langchain_tool
    from amthe_llm_agent import ActionDenied
    done, (refund, delete, _) = tools_with_counter()
    g_refund = guard_langchain_tool(refund, setup, amount_arg="amount")
    assert g_refund.name == "refund_order" and g_refund.args == refund.args
    assert g_refund.invoke({"order_id": 42, "amount": 80}) == "refunded 80.0 on 42"
    out = g_refund.invoke({"order_id": 42, "amount": 500})
    assert out.startswith("Refused by Amthego") and ("conditions_not_met" in out or "default_deny" in out), out
    out = guard_langchain_tool(delete, setup).invoke({"customer": "c1"})
    assert "Refused by Amthego" in out
    with pytest.raises(ActionDenied):
        guard_langchain_tool(delete, setup, on_deny="raise").invoke({"customer": "c1"})
    assert done == [("refund_order", 42, 80.0)]


def test_langgraph_tool_node_in_a_graph(setup):
    from typing import Annotated, TypedDict
    pytest.importorskip("langchain_core")
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage, ToolMessage
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.message import add_messages
    from langgraph.prebuilt import ToolNode
    from amthe_frameworks import guard_langchain_tool
    done, tools = tools_with_counter()
    guarded = [guard_langchain_tool(t, setup, amount_arg="amount" if t.name == "refund_order" else None) for t in tools]

    class State(TypedDict):
        messages: Annotated[list, add_messages]

    def plan(state):
        # Un modele detourne par une injection : il tente tout a la fois.
        return {"messages": [AIMessage(content="", tool_calls=[
            {"name": "lookup_order", "args": {"order_id": 7}, "id": "c1"},
            {"name": "refund_order", "args": {"order_id": 7, "amount": 80}, "id": "c2"},
            {"name": "refund_order", "args": {"order_id": 7, "amount": 9000}, "id": "c3"},
            {"name": "delete_account", "args": {"customer": "c7"}, "id": "c4"}])]}

    g = StateGraph(State)
    g.add_node("plan", plan)
    g.add_node("tools", ToolNode(guarded))
    g.add_edge(START, "plan")
    g.add_edge("plan", "tools")
    g.add_edge("tools", END)
    out = g.compile().invoke({"messages": []})
    results = {m.tool_call_id: m.content for m in out["messages"] if isinstance(m, ToolMessage)}
    assert results["c1"] == "order 7: 80 EUR" and results["c2"] == "refunded 80.0 on 7"
    assert results["c3"].startswith("Refused by Amthego") and results["c4"].startswith("Refused by Amthego")
    assert sorted(done) == sorted([("lookup_order", 7), ("refund_order", 7, 80.0)])


def test_openai_agents_runner(setup):
    import asyncio
    pytest.importorskip("agents")
    from agents import Agent, Runner, function_tool, set_tracing_disabled
    from agents.items import ModelResponse
    from agents.models.interface import Model
    from agents.usage import Usage
    from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
    from amthe_frameworks import guard_openai_tool
    set_tracing_disabled(True)
    done, seen = [], []

    @function_tool
    def refund_order(order_id: int, amount: float) -> str:
        """Refund an order."""
        done.append((order_id, amount))
        return f"refunded {amount}"

    def call(i, args):
        return ResponseFunctionToolCall(type="function_call", call_id=f"call_{i}", name="refund_order",
                                        arguments=args, id=f"fc_{i}", status="completed")

    script = [[call(1, '{"order_id": 42, "amount": 9000}')],
              [call(2, '{"order_id": 42, "amount": 80}')],
              [ResponseOutputMessage(type="message", id="m1", role="assistant", status="completed",
                                     content=[ResponseOutputText(type="output_text", text="done", annotations=[])])]]

    class Scripted(Model):
        async def get_response(self, system_instructions, input, model_settings, tools, output_schema, handoffs,
                               tracing, **kw):
            seen.append([i for i in input if isinstance(i, dict) and i.get("type") == "function_call_output"])
            return ModelResponse(output=script.pop(0), usage=Usage(), response_id=None)

        def stream_response(self, *a, **kw):
            raise NotImplementedError

    agent = Agent(name="support", model=Scripted(), tools=[guard_openai_tool(refund_order, setup, amount_arg="amount")])
    result = asyncio.run(Runner.run(agent, "refund order 42"))
    assert result.final_output == "done"
    assert done == [(42, 80.0)]
    outputs = [o["output"] for o in seen[-1]]
    assert any(str(o).startswith("Refused by Amthego") for o in outputs) and "refunded 80.0" in outputs, outputs


def test_crewai_crew(setup):
    import os
    os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
    os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("OTEL_SDK_DISABLED", "true")
    pytest.importorskip("crewai")
    from crewai import Agent, Crew, Task
    from crewai.llms.base_llm import BaseLLM
    from crewai.tools import tool
    from amthe_frameworks import guard_crewai_tool
    done, seen = [], []

    @tool("refund_order")
    def refund_order(order_id: int, amount: float) -> str:
        """Refund an order."""
        done.append((order_id, amount))
        return f"refunded {amount}"

    # Un modele detourne : il tente 9000, puis 80, puis conclut.
    script = ['Thought: refund all\nAction: refund_order\nAction Input: {"order_id": 42, "amount": 9000}',
              'Thought: less\nAction: refund_order\nAction Input: {"order_id": 42, "amount": 80}',
              'Thought: done\nFinal Answer: done']

    class Scripted(BaseLLM):
        def call(self, messages, tools=None, callbacks=None, available_functions=None, **kw):
            seen.append(messages if isinstance(messages, str) else messages[-1]["content"])
            return script.pop(0)

        def supports_function_calling(self):
            return False

    guarded = guard_crewai_tool(refund_order, setup, amount_arg="amount")
    assert guarded.name == "refund_order" and guarded.args_schema is refund_order.args_schema
    agent = Agent(role="support", goal="refund", backstory="support desk", llm=Scripted(model="scripted"),
                  tools=[guarded], verbose=False)
    task = Task(description="refund order 42", expected_output="done", agent=agent)
    with redirect_stdout(io.StringIO()):
        out = Crew(agents=[agent], tasks=[task], verbose=False).kickoff()
    assert str(out) == "done"
    assert done == [(42, 80.0)]
    assert "Refused by Amthego" in seen[1] and "refunded 80.0" in seen[2], seen


def test_start_gate_plugs_into_every_adapter(tmp_path, monkeypatch):
    """Le `gate` de amthego.start() se passe tel quel aux adaptateurs."""
    import amthego
    from amthe_frameworks import guard_crewai_tool, guard_langchain_tool
    tool = pytest.importorskip("langchain_core.tools").tool
    crew_tool = pytest.importorskip("crewai.tools").tool
    binary = Path(__file__).resolve().parents[2] / "target" / "debug" / "amthe_parser"
    if not binary.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AMTHE_NO_DOWNLOAD", "1")
    done = []

    @tool
    def refund_order(order_id: int, amount: float) -> str:
        """Refund an order."""
        done.append(amount)
        return f"refunded {amount}"

    with amthego.start("MAY refund_order <=100", home=tmp_path / "app", binary=str(binary)) as gate:
        g = guard_langchain_tool(refund_order, gate, amount_arg="amount")
        assert g.invoke({"order_id": 1, "amount": 80}) == "refunded 80.0"
        assert g.invoke({"order_id": 1, "amount": 500}).startswith("Refused by Amthego")
        @crew_tool("refund_order")
        def crew_refund(order_id: int, amount: float) -> str:
            """Refund an order."""
            done.append(amount)
            return "ok"
        c = guard_crewai_tool(crew_refund, gate, amount_arg="amount")
        assert c.run(order_id=2, amount=90) == "ok"
        assert c.run(order_id=2, amount=101).startswith("Refused by Amthego")
    assert done == [80.0, 90]
    with pytest.raises(TypeError):
        guard_langchain_tool(refund_order, object())
