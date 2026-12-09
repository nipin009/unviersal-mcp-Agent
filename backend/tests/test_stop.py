"""The Stop button: a run stopped by the user ends at once and leaves the conversation usable."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from mcp.types import CallToolResult
from nexus.agent.graph import AgentConfig, build_agent
from nexus.agent.runs import RunManager
from nexus.config import Settings
from nexus.security.policy import PolicyEngine


class HangingHub(FakeHub):
    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()

    async def call_tool(self, name: str, args: dict[str, Any], *a: Any, **k: Any) -> CallToolResult:
        self.entered.set()
        await asyncio.sleep(3600)
        raise AssertionError("not reached")


async def test_stop_ends_the_run_and_closes_unanswered_tool_calls() -> None:
    hub = HangingHub()
    model = ScriptedModel(
        script=[AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]), AIMessage("ok")]
    )
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    assert runs.stop("t1") is False  # nothing running

    stream = runs.start("t1", "u1", {"messages": [HumanMessage("look it up")]})
    events: list[dict[str, Any]] = []

    async def collect() -> None:
        async for e in stream:
            events.append(e)

    reader = asyncio.create_task(collect())
    await asyncio.wait_for(hub.entered.wait(), 2)
    assert runs.stop("t1") is True
    await asyncio.wait_for(reader, 2)

    assert events[-1] == {"type": "done", "status": "cancelled"}
    assert any(e["type"] == "message" and "stopped" in str(e["message"]["content"]) for e in events)
    state = await agent.aget_state({"configurable": {"thread_id": "t1"}})
    assert not state.next  # finished, not half-way through the tools step
    *_, answered, stopped = state.values["messages"]
    assert isinstance(answered, ToolMessage) and answered.tool_call_id == "c1"
    assert answered.status == "error"
    assert isinstance(stopped, AIMessage) and "stopped" in str(stopped.content)
    assert not runs.is_running("t1")

    # The conversation goes on normally.
    more = [e async for e in runs.start("t1", "u1", {"messages": [HumanMessage("never mind")]})]
    assert more[-1] == {"type": "done", "status": "completed"}
    await runs.shutdown()


async def test_shutdown_is_not_mistaken_for_a_stop() -> None:
    hub = HangingHub()
    model = ScriptedModel(script=[AIMessage("", tool_calls=[call("demo__lookup", {}, "c1")])])
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    runs.start("t1", "u1", {"messages": [HumanMessage("look")]})
    await asyncio.wait_for(hub.entered.wait(), 2)
    await runs.shutdown()
    state = await agent.aget_state({"configurable": {"thread_id": "t1"}})
    assert not any("stopped" in str(m.content) for m in state.values["messages"])


@pytest.mark.integration
async def test_stop_route(test_settings: Settings) -> None:
    from test_api import login
    from test_documents import app_with

    async with app_with(test_settings, [AIMessage("hi")]) as (client, _):
        h = await login(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        r = await client.post(f"/threads/{t['id']}/stop", headers=h)
        assert r.status_code == 409 and "no run" in r.text
        other = await client.post("/threads/00000000-0000-0000-0000-000000000000/stop", headers=h)
        assert other.status_code == 404
