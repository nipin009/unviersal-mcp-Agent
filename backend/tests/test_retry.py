"""Regenerate the last answer, or send an edited last message instead."""

from __future__ import annotations

from typing import Any

import pytest
from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from nexus.agent.graph import AgentConfig, build_agent
from nexus.agent.runs import RunManager, rewind_last_turn
from nexus.config import Settings
from nexus.security.policy import PolicyEngine


async def _run(runs: RunManager, text: str) -> list[dict[str, Any]]:
    return [e async for e in runs.start("t1", "u1", {"messages": [HumanMessage(text)]})]


async def test_rewind_removes_only_the_last_exchange() -> None:
    hub = FakeHub()
    model = ScriptedModel(
        script=[
            AIMessage("first"),
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]),
            AIMessage("second"),
            AIMessage("again"),
        ]
    )
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    assert await rewind_last_turn(agent, "t1") is None  # nothing yet
    await _run(runs, "hello")
    await _run(runs, "look it up")

    assert await rewind_last_turn(agent, "t1") == "look it up"
    state = await agent.aget_state({"configurable": {"thread_id": "t1"}})
    assert not state.next
    assert [m.content for m in state.values["messages"]] == ["hello", "first"]

    events = await _run(runs, "look it up")
    assert events[-1] == {"type": "done", "status": "completed"}
    state = await agent.aget_state({"configurable": {"thread_id": "t1"}})
    assert [str(m.content) for m in state.values["messages"]][-2:] == ["look it up", "again"]
    await runs.shutdown()


@pytest.mark.integration
async def test_retry_route(test_settings: Settings) -> None:
    from test_api import login, sse
    from test_documents import app_with

    script = [AIMessage("one"), AIMessage("two"), AIMessage("three")]
    async with app_with(test_settings, script) as (client, _):
        h = await login(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        url = f"/threads/{t['id']}"
        assert (await client.post(f"{url}/retry", headers=h)).status_code == 409  # empty

        await client.post(f"{url}/messages", json={"content": "Tell me"}, headers=h)
        r = await client.post(f"{url}/retry", headers=h)
        assert r.status_code == 200 and sse(r.text)[-1]["status"] == "completed"
        msgs = (await client.get(url, headers=h)).json()["messages"]
        assert [m["content"] for m in msgs] == ["Tell me", "two"]

        r = await client.post(f"{url}/retry", json={"content": "Tell me more"}, headers=h)
        assert r.status_code == 200
        msgs = (await client.get(url, headers=h)).json()["messages"]
        assert [m["content"] for m in msgs] == ["Tell me more", "three"]
