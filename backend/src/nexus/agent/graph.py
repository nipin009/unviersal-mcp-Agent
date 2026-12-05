"""The Nexus agent graph (LangGraph).

    START → agent ──tool calls──► tools ──► agent … ──no tool calls──► END
                  └─step limit──► limit ──► END

`tools` consults the policy engine; calls that need human approval pause the graph with
`interrupt()` *before anything executes* (on resume the node re-runs from the top, so no side
effect is ever duplicated). Resume with `Command(resume={tool_call_id: {...}})`, see
`ApprovalResponse`.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer, interrupt

from nexus.agent.prompts import build_system_prompt
from nexus.agent.tools import to_llm_tool
from nexus.mcp.hub import MCPHub, ToolNotFoundError, ToolSpec, result_to_text
from nexus.observability.logging import get_logger
from nexus.security.policy import Approval, Decision, PolicyEngine

log = get_logger(__name__)

MAX_IDENTICAL_CALLS = 2

# Receives one record per tool call (see nexus.db.audit.AuditRecord); must not raise.
AuditSink = Callable[[dict[str, Any]], Awaitable[None]]


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    steps: NotRequired[int]
    session_approvals: NotRequired[list[str]]  # tools the user approved for this thread


class ApprovalResponse(TypedDict, total=False):
    decision: Literal["approve", "approve_session", "reject", "edit"]
    args: dict[str, Any]  # replacement arguments when decision == "edit"
    message: str  # optional reason, shown to the model on reject


@dataclass
class AgentConfig:
    max_steps: int = 15
    timezone: str = "UTC"
    tool_result_max_chars: int = 30_000


@dataclass
class _Planned:
    call: ToolCall
    spec: ToolSpec | None
    decision: Decision | None
    error: str | None = None


def _current_turn(messages: list[AnyMessage]) -> list[AnyMessage]:
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], HumanMessage):
            return messages[i:]
    return messages


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _call_key(name: str, args: dict[str, Any]) -> str:
    return name + json.dumps(args, sort_keys=True, default=str)


def build_agent(
    model: BaseChatModel,
    hub: MCPHub,
    policy: PolicyEngine,
    config: AgentConfig | None = None,
    checkpointer: Checkpointer = None,
    audit: AuditSink | None = None,
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    cfg = config or AgentConfig()

    # ------------------------------------------------------------------ nodes
    async def agent(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        steps = state.get("steps", 0)
        specs = hub.list_tools()  # read live, so servers added at runtime are usable
        llm = model.bind_tools([to_llm_tool(s) for s in specs]) if specs else model
        system = SystemMessage(build_system_prompt(cfg.timezone, hub.server_instructions()))
        messages: list[AnyMessage] = [system, *state["messages"]]
        if steps >= cfg.max_steps - 1:
            messages.append(
                HumanMessage(
                    "[system] Step budget almost exhausted. Do not call more tools; answer now "
                    "with what you have and say what remains undone."
                )
            )
        response = await llm.ainvoke(messages, config)
        return {"messages": [response], "steps": steps + 1}

    async def tools(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        configurable = config.get("configurable", {})
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        session_ok = set(state.get("session_approvals", []))

        # Count identical calls earlier in this turn (excluding the current AI message).
        seen: dict[str, int] = {}
        for m in _current_turn(state["messages"][:-1]):
            if isinstance(m, AIMessage):
                for c in m.tool_calls:
                    k = _call_key(c["name"], c["args"])
                    seen[k] = seen.get(k, 0) + 1

        planned: list[_Planned] = []
        for call in last.tool_calls:
            try:
                spec = hub.get_tool(call["name"])
            except ToolNotFoundError:
                planned.append(_Planned(call, None, None, f"Unknown tool {call['name']!r}."))
                continue
            decision = policy.decide(spec)
            if decision.approval == Approval.DENY:
                planned.append(
                    _Planned(call, spec, decision, f"Blocked by policy: {decision.reason}.")
                )
            elif seen.get(_call_key(call["name"], call["args"]), 0) >= MAX_IDENTICAL_CALLS:
                planned.append(
                    _Planned(
                        call,
                        spec,
                        decision,
                        "You already made this exact call in this turn. Use the earlier result "
                        "or change the arguments.",
                    )
                )
            else:
                planned.append(_Planned(call, spec, decision))

        def needs_human(p: _Planned) -> bool:
            if p.error or p.decision is None or not p.decision.needs_approval:
                return False
            return not (p.decision.approval == Approval.ASK and p.call["name"] in session_ok)

        pending = [p for p in planned if needs_human(p)]
        responses: dict[str, ApprovalResponse] = {}
        if pending:
            raw = interrupt(
                {
                    "type": "approval_request",
                    "requests": [
                        {
                            "tool_call_id": p.call["id"],
                            "tool": p.call["name"],
                            "server": p.spec.server if p.spec else None,
                            "title": p.spec.title if p.spec else None,
                            "args": p.call["args"],
                            **(p.decision.as_dict() if p.decision else {}),
                        }
                        for p in pending
                    ],
                }
            )
            responses = raw if isinstance(raw, dict) else {}

        new_session_ok = set(session_ok)

        async def run(p: _Planned) -> ToolMessage:
            call_id = p.call["id"] or ""
            name = p.call["name"]
            args = p.call["args"]
            label = "auto"
            if p.error:
                msg = ToolMessage(p.error, tool_call_id=call_id, name=name, status="error")
                blocked = p.decision is not None and p.decision.approval == Approval.DENY
                await _audit(p, args, "blocked" if blocked else "auto", "skipped", None, p.error)
                return msg
            if needs_human(p):
                resp = responses.get(call_id, {})
                choice = resp.get("decision", "reject")
                if choice == "reject":
                    note = resp.get("message") or "no reason given"
                    await _audit(p, args, "rejected", "skipped", None, note)
                    return ToolMessage(
                        f"The user rejected this action ({note}). Do not retry it.",
                        tool_call_id=call_id,
                        name=name,
                        status="error",
                    )
                label = "approved"
                if choice == "edit" and isinstance(resp.get("args"), dict):
                    args, label = resp["args"], "edited"
                if choice == "approve_session":
                    new_session_ok.add(name)
                    label = "approved_session"
            elif p.decision is not None and p.decision.needs_approval:
                label = "approved_session"  # covered by an earlier session approval
            started = time.perf_counter()
            try:
                result = await hub.call_tool(name, args)
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
                await _audit(p, args, label, "error", _ms(started), err)
                return ToolMessage(
                    f"Tool call failed: {err}", tool_call_id=call_id, name=name, status="error"
                )
            text = result_to_text(result, cfg.tool_result_max_chars)
            await _audit(
                p,
                args,
                label,
                "error" if result.is_error else "success",
                _ms(started),
                text[:500] if result.is_error else None,
            )
            return ToolMessage(
                text,
                tool_call_id=call_id,
                name=name,
                status="error" if result.is_error else "success",
                artifact={"structured": result.structured_content, "args": args},
            )

        async def _audit(
            p: _Planned,
            args: dict[str, Any],
            decision: str,
            status: str,
            duration_ms: int | None,
            error: str | None,
        ) -> None:
            if audit is None:
                return
            await audit(
                {
                    "user_id": configurable.get("user_id"),
                    "thread_id": configurable.get("thread_id"),
                    "tool_call_id": p.call["id"] or "",
                    "server": p.spec.server if p.spec else None,
                    "tool": p.call["name"],
                    "risk": p.decision.risk.value if p.decision else None,
                    "decision": decision,
                    "status": status,
                    "duration_ms": duration_ms,
                    "args": args,
                    "error": error,
                }
            )

        messages = await asyncio.gather(*(run(p) for p in planned))
        return {"messages": list(messages), "session_approvals": sorted(new_session_ok)}

    async def limit(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        skipped = [
            ToolMessage(
                "Skipped: step limit reached.",
                tool_call_id=c["id"] or "",
                name=c["name"],
                status="error",
            )
            for c in last.tool_calls
        ]
        final = AIMessage(
            f"I stopped after {cfg.max_steps} steps without finishing. Here is where things "
            "stand; tell me how you'd like to continue."
        )
        return {"messages": [*skipped, final]}

    # ------------------------------------------------------------------ edges
    def route(state: AgentState) -> Literal["tools", "limit", "__end__"]:
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            return "limit" if state.get("steps", 0) >= cfg.max_steps else "tools"
        return "__end__"

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("limit", limit)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route)
    graph.add_edge("tools", "agent")
    graph.add_edge("limit", END)
    return graph.compile(checkpointer=checkpointer, name="nexus")
