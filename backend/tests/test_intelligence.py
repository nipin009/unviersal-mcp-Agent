"""Phase 6: context window/summary, long-term memory, planner, reflection."""

from __future__ import annotations

import uuid
from typing import Any

from fakes import FakeHub, ScriptedModel, call
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from nexus.agent.context import (
    ContextWindow,
    current_turn,
    estimate_tokens,
    is_note,
    note,
)
from nexus.agent.graph import AgentConfig, build_agent
from nexus.agent.planning import looks_multistep
from nexus.api.serialize import serialize_messages
from nexus.memory.store import MemoryStore
from nexus.memory.writer import MemoryWriter, should_extract
from nexus.security.policy import PolicyEngine


class WordEmbeddings(Embeddings):
    VOCAB = ("name", "vegetarian", "metric", "manager", "sql", "coffee", "pune", "delhi")

    def _v(self, t: str) -> list[float]:
        t = t.lower()
        return [float(w in t) for w in self.VOCAB] + [0.01]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._v(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._v(text)


def memory_store() -> MemoryStore:
    return MemoryStore(
        InMemoryStore(index={"dims": 9, "embed": WordEmbeddings(), "fields": ["text"]})
    )


def cfg(user: str | None = "u1") -> dict[str, Any]:
    return {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": user}}


def turn(text: str) -> dict[str, Any]:
    return {"messages": [HumanMessage(text)], "steps": 0}


# --------------------------------------------------------------------------- turns & notes
def test_notes_do_not_start_turns_and_are_hidden() -> None:
    msgs = [HumanMessage("hi"), AIMessage("let me check"), note("[system] continue")]
    assert current_turn(msgs)[0].content == "hi" and is_note(msgs[2])
    assert [m["content"] for m in serialize_messages(msgs)] == ["hi", "let me check"]


# --------------------------------------------------------------------------- context window
def _history(turns: int, chars: int = 2000) -> list[Any]:
    out: list[Any] = []
    for i in range(turns):
        out += [
            HumanMessage(f"question {i}"),
            AIMessage("", tool_calls=[call("demo__lookup", {"q": str(i)}, f"c{i}")]),
            ToolMessage("x" * chars, tool_call_id=f"c{i}", name="demo__lookup"),
            AIMessage(f"answer {i}"),
        ]
    return out


async def test_window_summarizes_old_turns_at_boundaries() -> None:
    model = ScriptedModel(script=[AIMessage("- user asked questions 0-6")])
    window = ContextWindow(model, budget_tokens=2000)
    msgs = _history(10)
    prepared = await window.prepare({"messages": msgs})
    upto = prepared.updates["summary_upto"]
    assert isinstance(msgs[upto], HumanMessage)  # cut at a user turn
    assert prepared.messages == msgs[upto:]
    assert prepared.summary == "- user asked questions 0-6"
    assert estimate_tokens(prepared.messages) <= 2000
    # Already summarized: no second LLM call while it fits.
    again = await window.prepare(
        {"messages": msgs, "summary": prepared.summary, "summary_upto": upto}
    )
    assert again.updates == {} and len(model.seen) == 1


async def test_window_shrinks_huge_current_turn_without_mutating_state() -> None:
    msgs = [HumanMessage("big"), *_history(1, 30_000)[1:3]]
    msgs += [
        AIMessage("", tool_calls=[call("demo__lookup", {"q": "b"}, "b")]),
        ToolMessage("y" * 30_000, tool_call_id="b", name="demo__lookup"),
        AIMessage("", tool_calls=[call("demo__lookup", {"q": "c"}, "c")]),
        ToolMessage("z" * 30_000, tool_call_id="c", name="demo__lookup"),
    ]
    prepared = await ContextWindow(None, budget_tokens=5000).prepare({"messages": msgs})
    assert len(str(prepared.messages[2].content)) < 2000  # oldest tool result truncated
    assert len(str(msgs[2].content)) == 30_000  # state untouched


async def test_agent_sends_summary_after_the_system_prompt() -> None:
    model = ScriptedModel(script=[AIMessage("- earlier stuff"), AIMessage("final")])
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(context_budget_tokens=1500),
        checkpointer=InMemorySaver(),
    )
    out = await agent.ainvoke({"messages": [*_history(8), HumanMessage("now?")], "steps": 0}, cfg())
    sent = model.seen[-1]
    # the summary is a note right after the system prompt, which stays unchanged (cacheable)
    assert "earlier stuff" not in str(sent[0].content)
    assert "earlier stuff" in str(sent[1].content) and "[Summary" in str(sent[1].content)
    assert out["summary_upto"] > 0 and len(out["messages"]) == 8 * 4 + 2  # history kept whole


# --------------------------------------------------------------------------- memory store
async def test_memory_is_per_user_and_recall_includes_small_sets() -> None:
    mem = memory_store()
    await mem.add("u1", "User is vegetarian.", "preference")
    await mem.add("u2", "User drinks coffee.")
    assert [m.text for m in await mem.recall("u1", "anything")] == ["User is vegetarian."]
    assert await mem.delete("u2", (await mem.list("u1"))[0].id) is False  # not yours
    big = memory_store()
    for i in range(45):
        await big.add("u", f"User fact number {i}.")
    await big.add("u", "User prefers metric units.", "preference")
    await big.add("u", "User's manager is Ravi.")
    got = [m.text for m in await big.recall("u", "email my manager", k=3)]
    assert "User prefers metric units." in got and "User's manager is Ravi." in got
    assert len(got) <= 4


async def test_agent_recalls_memories_into_prompt_for_the_right_user() -> None:
    mem = memory_store()
    await mem.add("u1", "User's name is Priya.")
    model = ScriptedModel(script=[AIMessage("Hi Priya"), AIMessage("Hi")])
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
        memory=mem,
    )
    await agent.ainvoke(turn("hello"), cfg("u1"))
    assert "Priya" in "".join(str(m.content) for m in model.seen[0])  # in the turn note
    await agent.ainvoke(turn("hello"), cfg("u2"))
    assert "Priya" not in "".join(str(m.content) for m in model.seen[1])


# --------------------------------------------------------------------------- memory writer
def test_gate() -> None:
    assert should_extract("Please remember I'm vegetarian")
    assert should_extract("call me Sam from now on")
    assert not should_extract("what's the capital of Peru?")


async def test_writer_applies_ops_safely() -> None:
    mem = memory_store()
    old = await mem.add("u", "User lives in Pune.")
    other = await mem.add("u", "User drinks coffee.")
    model = ScriptedModel(
        script=[],
        structured=[
            {
                "add": [
                    {"text": "User is vegetarian.", "kind": "preference"},
                    {"text": "User's password is hunter2.", "kind": "fact"},  # secret: dropped
                ],
                "update": [
                    {"id": old, "text": "User lives in Delhi."},
                    {"id": "made-up", "text": "x"},  # unknown id: ignored
                ],
                "delete": [other, "nope"],
            }
        ],
    )
    turn_msgs = [
        HumanMessage("Remember: I'm vegetarian, I moved to Delhi, forget the coffee"),
        AIMessage("ok"),
    ]
    applied = await MemoryWriter(model, mem).process("u", "t1", turn_msgs)
    texts = sorted(m.text for m in await mem.list("u"))
    assert texts == ["User is vegetarian.", "User lives in Delhi."]
    assert len(applied.add) == 1 and applied.delete == [other]


async def test_writer_skips_ungated_turns() -> None:
    model = ScriptedModel(script=[], structured=[])  # would raise if called
    ops = await MemoryWriter(model, memory_store()).process(
        "u", "t", [HumanMessage("what's 2+2?"), AIMessage("4")]
    )
    assert not ops.add and not ops.update and not ops.delete


# --------------------------------------------------------------------------- planner & reflect
def test_multistep_heuristic() -> None:
    assert looks_multistep("Count the orders by status, and then save the counts as a note")
    assert looks_multistep("Find the report in Drive and email it to Ravi with a short summary")
    assert not looks_multistep("What time is it in Tokyo?")
    assert not looks_multistep("Summarize this article for me please, it is about history")


async def test_planner_plan_reaches_prompt() -> None:
    model = ScriptedModel(script=[AIMessage("1. look up\n2. save it\nchatter"), AIMessage("done")])
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(planner="always"),
        checkpointer=InMemorySaver(),
    )
    out = await agent.ainvoke(turn("look something up and then save it"), cfg())
    assert out["plan"] == "1. look up\n2. save it"
    assert "2. save it" in "".join(str(m.content) for m in model.seen[1])


async def test_reflection_sends_agent_back_once() -> None:
    model = ScriptedModel(
        script=[
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "a"}, "c1")]),
            AIMessage("partial answer"),
            AIMessage("complete answer"),
        ],
        structured=[{"complete": False, "missing": "the second part"}],
    )
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(reflect=True),
        checkpointer=InMemorySaver(),
    )
    out = await agent.ainvoke(turn("do a and b"), cfg())
    assert out["messages"][-1].content == "complete answer"
    assert out["reflections"] == 1 and model.structured == []  # one review only
    assert any(is_note(m) and "second part" in str(m.content) for m in out["messages"])
