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
    assert str(second[-1].content) == "and again\n"  # line-ended for Ollama (see _line_ended)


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
    # small talk and follow-ups need no new tool: the list stays exactly as it was
    for chat in ["thanks!", "and in London?", "hi, how are you?"]:
        kept = await sel.select(specs, chat, shown=shown, sticky_max=20)
        assert [s.qualified_name for s in kept] == shown, chat
    # tools used in the turn are still added even then
    used = await sel.select(specs, "thanks!", keep={"db__execute_sql"}, shown=shown, sticky_max=20)
    assert [s.qualified_name for s in used] == [*shown, "db__execute_sql"]


async def test_clear_need_from_meaning_or_words() -> None:
    from nexus.agent.tool_selection import Ranked

    sel = ToolSelector(embeddings=None)
    s = _spec("x", "t", "d")
    assert sel.clear_need([Ranked(s, 1.7, 0.50)])  # shares the request's words
    assert sel.clear_need([Ranked(s, 0.0, 0.65)])  # close in meaning
    assert not sel.clear_need([Ranked(s, 0.0, 0.58), Ranked(s, 0.4, None)])  # "thanks!"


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


class ChatOllama(ScriptedModel):
    """Named like the real class: after_turn prewarms only for a local Ollama model."""

    num_predict: int | None = None


def _ollama_agent(script: list[AIMessage], **cfg: Any) -> tuple[Any, ChatOllama]:
    model = ChatOllama(script=script)
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(timezone="UTC", **cfg),
        checkpointer=InMemorySaver(),
    )
    return agent, model


async def test_prewarm_reads_exactly_what_the_next_message_starts_with() -> None:
    agent, model = _ollama_agent(
        [
            AIMessage("first answer"),
            AIMessage("(warm-up output, discarded)"),
            AIMessage("second answer"),
        ]
    )
    await agent.ainvoke({"messages": [HumanMessage("hello")]}, _cfg())
    await agent.nexus_after_turn(_cfg())
    await agent.ainvoke({"messages": [HumanMessage("and again")]}, _cfg())
    _, warm, second = model.seen
    # the warm-up sends the conversation so far plus a stand-in for the next message ...
    assert [m.content for m in warm[:-1]] == [m.content for m in second[: len(warm) - 1]]
    assert warm[-1].content != second[len(warm) - 1].content  # "…" vs the real message
    assert model.bound[1] == model.bound[2]  # ... with the same tools
    state = await agent.aget_state(_cfg())
    assert state.next == ()  # still finished; the warm-up is not part of the conversation
    assert [m.content for m in state.values["messages"]] == [
        "hello",
        "first answer",
        "and again",
        "second answer",
    ]


async def test_after_turn_summarizes_while_the_user_reads() -> None:
    long = "word " * 300
    script = [AIMessage(f"answer {i} {long}") for i in range(4)]
    agent, model = _ollama_agent(
        [*script, AIMessage("- earlier: four questions")],
        context_budget_tokens=2000,
        prewarm=False,
    )
    for i in range(4):
        await agent.ainvoke({"messages": [HumanMessage(f"question {i}")]}, _cfg())
    calls = len(model.seen)
    await agent.nexus_after_turn(_cfg())
    assert len(model.seen) == calls + 1  # one summarizer call, no prewarm
    state = await agent.aget_state(_cfg())
    assert state.values["summary"] == "- earlier: four questions"
    assert state.values["summary_upto"] > 0 and state.next == ()
    # nothing to do when already summarized
    await agent.nexus_after_turn(_cfg())
    assert len(model.seen) == calls + 1


async def test_after_turn_skips_a_conversation_awaiting_approval() -> None:
    agent, model = _ollama_agent([])
    await agent.nexus_after_turn(_cfg())  # no conversation yet: nothing to do
    assert model.seen == []


async def test_new_message_cancels_the_after_turn_work() -> None:
    from nexus.agent.runs import RunManager

    started, cancelled = asyncio.Event(), asyncio.Event()

    async def slow(config: Any) -> None:
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    model = ScriptedModel(script=[AIMessage("one"), AIMessage("two")])
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    agent.nexus_after_turn = slow
    runs = RunManager(agent, FakeHub(), PolicyEngine())  # type: ignore[arg-type]
    events = [e async for e in runs.start("t1", "u1", {"messages": [HumanMessage("hi")]})]
    assert events[-1] == {"type": "done", "status": "completed"}
    await asyncio.wait_for(started.wait(), 2)
    events = [e async for e in runs.start("t1", "u1", {"messages": [HumanMessage("again")]})]
    assert cancelled.is_set() and events[-1]["status"] == "completed"
    await runs.shutdown()


async def test_runs_nobody_replies_to_skip_the_after_turn_work() -> None:
    from nexus.agent.runs import RunManager

    calls: list[Any] = []

    async def work(config: Any) -> None:
        calls.append(config)

    agent = build_agent(
        ScriptedModel(script=[AIMessage("one")]),
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    agent.nexus_after_turn = work
    runs = RunManager(agent, FakeHub(), PolicyEngine())  # type: ignore[arg-type]
    inp = {"messages": [HumanMessage("hi")]}
    events = [e async for e in runs.start("t1", "u1", inp, after_turn=False)]
    assert events[-1] == {"type": "done", "status": "completed"}
    await asyncio.sleep(0.05)
    assert calls == [] and not runs._after
    await runs.shutdown()


async def test_a_summary_is_written_once_even_if_its_update_is_lost() -> None:
    """A run stopped after summarizing loses the state update; the next one reuses the text."""
    from nexus.agent.context import ContextWindow

    model = ScriptedModel(script=[AIMessage("- earlier: two questions"), AIMessage("other")])
    window = ContextWindow(model, budget_tokens=300)
    long = "word " * 200
    messages: list[Any] = []
    for i in range(3):
        messages += [HumanMessage(f"q{i}", id=f"h{i}"), AIMessage(f"a{i} {long}", id=f"a{i}")]
    state = {"messages": messages}

    first = await window.prepare(state)
    again = await window.prepare(state)  # as if `first.updates` never reached the checkpoint

    assert first.updates and first.updates == again.updates
    assert first.summary == "- earlier: two questions"
    assert len(model.seen) == 1  # written once


async def test_a_stopped_run_still_prepares_the_next_message() -> None:
    from fakes import call
    from nexus.agent.runs import RunManager
    from test_stop import HangingHub

    prepared: list[Any] = []

    async def work(config: Any) -> None:
        prepared.append(config["configurable"]["thread_id"])

    hub = HangingHub()
    agent = build_agent(
        ScriptedModel(script=[AIMessage("", tool_calls=[call("demo__lookup", {}, "c1")])]),
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    agent.nexus_after_turn = work
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    stream = runs.start("t1", "u1", {"messages": [HumanMessage("look it up")]})
    reader = asyncio.create_task(_drain(stream))
    await asyncio.wait_for(hub.entered.wait(), 2)
    runs.stop("t1")
    events = await asyncio.wait_for(reader, 2)
    assert events[-1] == {"type": "done", "status": "cancelled"}
    await asyncio.sleep(0.05)
    assert prepared == ["t1"]
    await runs.shutdown()


async def _drain(stream: Any) -> list[dict[str, Any]]:
    return [e async for e in stream]


async def test_a_local_model_reads_less_of_a_huge_tool_result() -> None:
    from fakes import call
    from langchain_core.messages import ToolMessage
    from mcp.types import CallToolResult, TextContent

    class BigHub(FakeHub):
        async def call_tool(self, name: str, args: dict[str, Any], *a: Any, **k: Any) -> Any:
            return CallToolResult(content=[TextContent(type="text", text="x" * 20_000)])

    async def tool_result_length(model: ScriptedModel) -> int:
        agent = build_agent(
            model,
            BigHub(),  # type: ignore[arg-type]
            PolicyEngine(),
            AgentConfig(tool_result_max_chars=30_000, tool_result_max_chars_local=8_000),
            checkpointer=InMemorySaver(),
        )
        state = await agent.ainvoke({"messages": [HumanMessage("look it up")]}, _cfg())
        result = next(m for m in state["messages"] if isinstance(m, ToolMessage))
        return len(str(result.content))

    script = [AIMessage("", tool_calls=[call("demo__lookup", {}, "c1")]), AIMessage("done")]
    local = await tool_result_length(ChatOllama(script=list(script)))
    hosted = await tool_result_length(ScriptedModel(script=list(script)))
    assert 8_000 <= local < 8_100  # cut, with a note saying how much
    assert hosted == 20_000  # hosted models read fast: the whole result
