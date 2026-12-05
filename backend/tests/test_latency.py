"""Prompt-cache friendliness and other latency measures.

A local model server (Ollama) reuses its cache of a prompt's longest unchanged prefix. These
tests pin the properties that make consecutive turns share that prefix: a stable system prompt,
per-turn context after the user's message, and a tool list that only changes when needed."""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Any

from fakes import FakeHub, ScriptedModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from nexus.agent.graph import AgentConfig, build_agent, with_context
from nexus.agent.tool_selection import ToolSelector
from nexus.config import Settings
from nexus.mcp.hub import ToolSpec
from nexus.runtime import Runtime, last_turns
from nexus.security.policy import PolicyEngine


def _cfg() -> dict[str, Any]:
    return {"configurable": {"thread_id": "t-latency", "user_id": "u1"}}


async def test_consecutive_turns_share_the_prompt_prefix() -> None:
    model = ScriptedModel(script=[AIMessage("first answer"), AIMessage("second answer")])
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(timezone="Asia/Tokyo"),
        checkpointer=InMemorySaver(),
    )
    await agent.ainvoke({"messages": [HumanMessage("hello")]}, _cfg())
    await agent.ainvoke({"messages": [HumanMessage("and again")]}, _cfg())
    first, second = model.seen
    # identical system prompt: the date and time zone, but no clock
    assert first[0].content == second[0].content
    system = str(first[0].content)
    assert "Current date:" in system and "Asia/Tokyo" in system
    assert re.search(r"\d\d:\d\d", system) is None  # no clock: it would change every minute
    # with nothing to add for the turn, no context note: turn 2 extends turn 1's prompt exactly
    assert [m.content for m in second[: len(first)]] == [m.content for m in first]
    assert str(second[-1].content) == "and again"


def test_context_note_goes_after_the_turns_first_message() -> None:
    msgs = [HumanMessage("q1"), AIMessage("a1"), HumanMessage("q2"), AIMessage("", id="x")]
    out = with_context(msgs, "CTX")
    assert [str(m.content) for m in out] == ["q1", "a1", "q2", "CTX", ""]
    assert [str(m.content) for m in with_context([], "CTX")] == ["CTX"]


def _spec(server: str, name: str, desc: str) -> ToolSpec:
    return ToolSpec(server, name, f"{server}__{name}", desc, {"type": "object"}, None)


async def test_selector_keeps_the_previous_tool_list_unless_a_best_match_is_missing() -> None:
    specs = [_spec("s", f"tool{i}", f"does thing number {i}") for i in range(30)]
    specs.append(_spec("db", "execute_sql", "run a SQL query against the database"))
    sel = ToolSelector(embeddings=None, top_k=8, threshold=10, sticky_add=2)
    shown = [s.qualified_name for s in specs[:12]]
    # nothing new needed: exactly the same list, same order
    same = await sel.select(specs, "does thing number 3", shown=shown, sticky_max=20)
    assert [s.qualified_name for s in same] == shown
    # a best match that is missing gets appended at the end
    more = await sel.select(specs, "run a SQL query", shown=shown, sticky_max=20)
    names = [s.qualified_name for s in more]
    assert names[:12] == shown and "db__execute_sql" in names[12:]
    # over the cap: a fresh selection instead
    fresh = await sel.select(specs, "run a SQL query", shown=shown, sticky_max=12)
    assert len(fresh) == 8 and "db__execute_sql" in [s.qualified_name for s in fresh]


def test_last_turns() -> None:
    msgs = [HumanMessage("q1"), AIMessage("a1"), HumanMessage("q2"), AIMessage("a2")]
    assert [[str(m.content) for m in t] for t in last_turns(msgs, 2)] == [
        ["q1", "a1"],
        ["q2", "a2"],
    ]
    assert len(last_turns(msgs, 5)) == 2


class _Writer:
    def __init__(self) -> None:
        self.turns: list[str] = []

    async def process(self, user_id: str | None, thread_id: str, turn: list[Any]) -> None:
        self.turns.append(str(turn[0].content))


async def test_memory_extraction_waits_for_a_quiet_moment_and_batches_turns() -> None:
    msgs = [HumanMessage("q1"), AIMessage("a1"), HumanMessage("q2"), AIMessage("a2")]

    class Agent:
        async def aget_state(self, config: Any) -> Any:
            return SimpleNamespace(values={"messages": msgs})

    writer = _Writer()
    rt = Runtime(
        Settings(memory_write_delay_s=0.2),
        None,  # type: ignore[arg-type]
        PolicyEngine(),
        None,  # type: ignore[arg-type]
        Agent(),  # type: ignore[arg-type]
        None,
        writer,  # type: ignore[arg-type]
    )
    busy = True
    rt.is_busy = lambda: busy
    rt.after_turn("u1", "t1")
    rt.after_turn("u1", "t1")  # a second turn before the first was processed
    await asyncio.sleep(0.5)
    assert writer.turns == []  # a run is in progress: still waiting
    busy = False
    await asyncio.sleep(0.4)
    assert writer.turns == ["q1", "q2"]  # both turns, once, in order
    await rt.drain()
