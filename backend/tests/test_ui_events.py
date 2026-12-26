"""What the UI gets beyond the answer: phase events while a run works, and message times."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import pairwise
from typing import Any

from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from nexus.agent.context import AT_KEY
from nexus.agent.graph import AgentConfig, add_stamped_messages, build_agent
from nexus.agent.runs import RunManager
from nexus.api.serialize import serialize_message
from nexus.security.policy import PolicyEngine


def _agent(script: list[AIMessage]) -> tuple[Any, FakeHub]:
    hub = FakeHub()
    agent = build_agent(
        ScriptedModel(script=script),
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    return agent, hub


async def test_phase_events_follow_the_graph_and_only_on_change() -> None:
    agent, hub = _agent(
        [AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]), AIMessage("done")]
    )
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    events = [e async for e in runs.start("t1", "u1", {"messages": [HumanMessage("look")]})]
    phases = [e["phase"] for e in events if e["type"] == "phase"]

    assert phases[:4] == ["preparing", "thinking", "tools", "thinking"]
    assert all(a != b for a, b in pairwise(phases))  # no repeats
    first_phase = next(i for i, e in enumerate(events) if e["type"] == "phase")
    first_token = next(i for i, e in enumerate(events) if e["type"] in ("token", "tool_call"))
    assert first_phase < first_token  # sent before anything else happens
    assert events[-1] == {"type": "done", "status": "completed"}
    await runs.shutdown()


async def test_new_messages_get_a_time_and_old_ones_keep_theirs() -> None:
    old = HumanMessage("earlier", id="m1")
    old.response_metadata[AT_KEY] = "2026-01-01T00:00:00+00:00"
    unstamped = AIMessage("from before timestamps", id="m2")

    merged = add_stamped_messages([old, unstamped], [HumanMessage("now", id="m3")])

    assert merged[0].response_metadata[AT_KEY] == "2026-01-01T00:00:00+00:00"
    assert AT_KEY not in merged[1].response_metadata  # not invented for existing messages
    at = datetime.fromisoformat(merged[2].response_metadata[AT_KEY])
    assert abs((datetime.now(UTC) - at).total_seconds()) < 5


async def test_a_run_stores_times_that_the_api_returns() -> None:
    agent, hub = _agent([AIMessage("hi there")])
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    _ = [e async for e in runs.start("t2", "u1", {"messages": [HumanMessage("hello")]})]
    state = await agent.aget_state({"configurable": {"thread_id": "t2"}})
    shown = [s for m in state.values["messages"] if (s := serialize_message(m))]

    assert [s["role"] for s in shown] == ["user", "assistant"]
    assert all("at" in s for s in shown)
    assert shown[0]["at"] <= shown[1]["at"]
    assert serialize_message(AIMessage("no time", id="x")) == {
        "id": "x",
        "role": "assistant",
        "content": "no time",
        "tool_calls": [],
    }
    await runs.shutdown()


async def test_a_faulty_answer_is_taken_off_the_screen() -> None:
    agent, hub = _agent([AIMessage("]}", id="bad"), AIMessage("Two documents.")])
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    events = [e async for e in runs.start("t3", "u1", {"messages": [HumanMessage("docs?")]})]
    shown: list[str] = []
    for e in events:
        if e["type"] == "message":
            shown.append(e["message"]["id"])
        elif e["type"] == "message_removed":
            shown.remove(e["id"])
    assert "bad" not in shown and len(shown) == 1
    await runs.shutdown()


async def test_tool_results_say_when_they_are_the_users_own_data() -> None:
    for private in (set(), {"demo__lookup"}):
        agent, hub = _agent(
            [AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]), AIMessage("done")]
        )
        hub.private = private
        runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
        events = [e async for e in runs.start("t1", "u1", {"messages": [HumanMessage("look")]})]
        [result] = [e for e in events if e["type"] == "tool_result"]
        assert result["own_data"] is bool(private)
        await runs.shutdown()
