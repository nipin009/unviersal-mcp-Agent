from __future__ import annotations

import uuid
from typing import Any

from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from nexus.agent.graph import AgentConfig, build_agent
from nexus.security.policy import PolicyEngine


def make(script: list[AIMessage], max_steps: int = 10) -> tuple[Any, FakeHub, dict[str, Any]]:
    hub = FakeHub()
    agent = build_agent(
        ScriptedModel(script=script, seen=[]),
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(max_steps=max_steps),
        checkpointer=InMemorySaver(),
    )
    return agent, hub, {"configurable": {"thread_id": str(uuid.uuid4())}}


def turn(text: str) -> dict[str, Any]:
    return {"messages": [{"role": "user", "content": text}], "steps": 0}


def tool_msgs(state: dict[str, Any]) -> list[ToolMessage]:
    return [m for m in state["messages"] if isinstance(m, ToolMessage)]


async def test_read_tool_runs_without_approval() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]),
            AIMessage("answer"),
        ]
    )
    out = await agent.ainvoke(turn("go"), cfg)
    assert hub.calls == [("demo__lookup", {"q": "x"})]
    assert out["messages"][-1].content == "answer"
    assert "__interrupt__" not in out


async def test_write_tool_interrupts_then_approve() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__save", {"q": "x"}, "c1")]),
            AIMessage("saved"),
        ]
    )
    out = await agent.ainvoke(turn("save it"), cfg)
    req = out["__interrupt__"][0].value["requests"][0]
    assert req["tool"] == "demo__save" and req["risk"] == "write" and req["approval"] == "ask"
    assert hub.calls == []  # nothing executed before approval
    out = await agent.ainvoke(Command(resume={"c1": {"decision": "approve"}}), cfg)
    assert hub.calls == [("demo__save", {"q": "x"})]
    assert out["messages"][-1].content == "saved"


async def test_reject_returns_error_to_model_and_skips_call() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__wipe", {}, "c1")]),
            AIMessage("ok, not wiping"),
        ]
    )
    await agent.ainvoke(turn("wipe"), cfg)
    out = await agent.ainvoke(Command(resume={"c1": {"decision": "reject", "message": "no"}}), cfg)
    assert hub.calls == []
    msg = tool_msgs(out)[-1]
    assert msg.status == "error" and "rejected" in str(msg.content)


async def test_edit_replaces_arguments() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__save", {"q": "typo"}, "c1")]),
            AIMessage("done"),
        ]
    )
    await agent.ainvoke(turn("save"), cfg)
    await agent.ainvoke(Command(resume={"c1": {"decision": "edit", "args": {"q": "fixed"}}}), cfg)
    assert hub.calls == [("demo__save", {"q": "fixed"})]


async def test_session_approval_is_remembered_for_ask_tools() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__save", {"q": "1"}, "c1")]),
            AIMessage("one"),
            AIMessage("", tool_calls=[call("demo__save", {"q": "2"}, "c2")]),
            AIMessage("two"),
        ]
    )
    await agent.ainvoke(turn("first"), cfg)
    await agent.ainvoke(Command(resume={"c1": {"decision": "approve_session"}}), cfg)
    out = await agent.ainvoke(turn("second"), cfg)
    assert "__interrupt__" not in out
    assert [a["q"] for _, a in hub.calls] == ["1", "2"]


async def test_write_alongside_read_is_deferred() -> None:
    """A write requested in the same step as a read would use data the model hasn't seen."""
    agent, hub, cfg = make(
        [
            AIMessage(
                "",
                tool_calls=[call("demo__lookup", {"q": "r"}, "c1"), call("demo__wipe", {}, "c2")],
            ),
            AIMessage("done"),
        ]
    )
    out = await agent.ainvoke(turn("both"), cfg)
    assert "__interrupt__" not in out  # nothing to approve: the write was not attempted
    assert hub.calls == [("demo__lookup", {"q": "r"})]
    deferred = next(m for m in tool_msgs(out) if m.tool_call_id == "c2")
    assert deferred.status == "error" and "Wait for those results" in str(deferred.content)


async def test_batch_of_writes_runs_only_after_approval() -> None:
    agent, hub, cfg = make(
        [
            AIMessage(
                "",
                tool_calls=[call("demo__save", {"v": 1}, "c1"), call("demo__wipe", {}, "c2")],
            ),
            AIMessage("done"),
        ]
    )
    out = await agent.ainvoke(turn("both"), cfg)
    assert len(out["__interrupt__"][0].value["requests"]) == 2
    assert hub.calls == []  # nothing runs before the decision, so a re-run never duplicates
    await agent.ainvoke(
        Command(resume={"c1": {"decision": "approve"}, "c2": {"decision": "reject"}}), cfg
    )
    assert hub.calls == [("demo__save", {"v": 1})]


async def test_unknown_tool_reported_to_model() -> None:
    agent, _hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("nope__tool", {}, "c1")]),
            AIMessage("sorry"),
        ]
    )
    out = await agent.ainvoke(turn("x"), cfg)
    assert "Unknown tool" in str(tool_msgs(out)[0].content)


async def test_duplicate_call_guard() -> None:
    same = {"q": "same"}
    agent, hub, cfg = make(
        [AIMessage("", tool_calls=[call("demo__lookup", same, f"c{i}")]) for i in range(4)]
        + [AIMessage("stop")]
    )
    out = await agent.ainvoke(turn("loop"), cfg)
    assert len(hub.calls) == 2
    assert "already made this exact call" in str(tool_msgs(out)[-1].content)


async def test_step_limit_closes_open_tool_calls() -> None:
    agent, _hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__lookup", {"q": str(i)}, f"c{i}")])
            for i in range(10)
        ],
        max_steps=3,
    )
    out = await agent.ainvoke(turn("forever"), cfg)
    last_ai = out["messages"][-1]
    assert isinstance(last_ai, AIMessage) and "stopped after 3 steps" in str(last_ai.content)
    ids = {c["id"] for m in out["messages"] if isinstance(m, AIMessage) for c in m.tool_calls}
    assert ids == {m.tool_call_id for m in tool_msgs(out)}  # every call answered


async def test_empty_reply_is_retried_and_removed() -> None:
    agent, _hub, cfg = make([AIMessage("", id="empty-1"), AIMessage("The answer is 7.")])
    out = await agent.ainvoke(turn("what is it?"), cfg)
    ais = [m for m in out["messages"] if isinstance(m, AIMessage)]
    assert [str(m.content) for m in ais] == ["The answer is 7."]  # blank reply dropped


async def test_persistent_empty_reply_gives_an_explanation() -> None:
    agent, _hub, cfg = make([AIMessage("", id=f"e{i}") for i in range(3)])
    out = await agent.ainvoke(turn("what is it?"), cfg)
    ais = [m for m in out["messages"] if isinstance(m, AIMessage)]
    assert len(ais) == 1 and "empty reply" in str(ais[0].content)
