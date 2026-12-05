"""The Nexus agent graph (LangGraph).

    START → prepare → agent ──tool calls──► tools ──► agent …
                        │ └─step limit──► limit ──► END
                        └─no tool calls─► [nudge → agent] [reflect → agent | END] END

`prepare` runs once per user turn: recalls long-term memories and, for multi-step requests,
makes a short plan. `agent` sees a token-budgeted window of the conversation (older turns are
summarized). `nudge` handles "I'll do X" replies without a tool call; `reflect` checks a
tool-using answer for completeness and can send the agent back once.

`tools` consults the policy engine; calls that need human approval pause the graph with
`interrupt()` *before anything executes* (on resume the node re-runs from the top, so no side
effect is ever duplicated). Resume with `Command(resume={tool_call_id: {...}})`, see
`ApprovalResponse`.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer, interrupt

from nexus.agent.context import (
    ContextWindow,
    Prepared,
    current_turn,
    is_user_message,
    note,
    text_of,
    turn_start,
)
from nexus.agent.planning import PlannerMode, looks_multistep, make_plan, reflect
from nexus.agent.prompts import build_system_prompt, build_turn_context
from nexus.agent.tool_selection import FIND_TOOLS, ToolSelector, find_tools_definition
from nexus.agent.tools import to_llm_tool
from nexus.documents.library import DocumentLibrary
from nexus.mcp.hub import MCPHub, ToolNotFoundError, ToolSpec, result_to_text
from nexus.mcp.local import ToolContext, tool_context
from nexus.memory.store import MemoryStore
from nexus.observability.logging import get_logger
from nexus.security.policy import Approval, Decision, PolicyEngine, Risk

log = get_logger(__name__)

MAX_IDENTICAL_CALLS = 2
MAX_NUDGES = 2
MAX_REFLECTIONS = 1
# "Let me check the tables…" with no tool call: the model announced work but stopped.
_INTENT = re.compile(
    r"\b(i'?ll|i will|let me|let's|i am going to|i'm going to|next,? i)\b[^.?!]{0,80}?"
    r"\b(call|use|run|check|query|list|search|fetch|open|look|verify|try|create|read|inspect|"
    r"find|get)\b",
    re.IGNORECASE,
)
NUDGE = (
    "[system] You described a next step but did not call a tool. If more work is needed, call "
    "the tool now. Otherwise give your final answer."
)

AUTO_RETRIEVAL = "documents__search_auto"  # audit name of the per-message passage retrieval

EMPTY_NUDGE = (
    "Your last reply was empty. Answer the user's latest message now, or call the tool you "
    "need with valid arguments."
)


def is_empty_reply(m: AnyMessage) -> bool:
    """No text and no tool call: e.g. a malformed tool call the provider couldn't parse."""
    return isinstance(m, AIMessage) and not m.tool_calls and not text_of(m).strip()


# Receives one record per tool call (see nexus.db.audit.AuditRecord); must not raise.
AuditSink = Callable[[dict[str, Any]], Awaitable[None]]


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    steps: NotRequired[int]
    session_approvals: NotRequired[list[str]]  # tools the user approved for this thread
    discovered_tools: NotRequired[list[str]]  # found via find_tools during the current turn
    nudges: NotRequired[int]  # continuation nudges used in the current turn
    reflections: NotRequired[int]  # self-checks used in the current turn
    plan: NotRequired[str | None]  # plan for the current turn
    memories: NotRequired[list[str]]  # long-term memories recalled for the current turn
    documents: NotRequired[list[str]]  # descriptions of documents attached to the conversation
    doc_passages: NotRequired[list[str]]  # passages retrieved for the current user message
    summary: NotRequired[str | None]  # running summary of messages[:summary_upto]
    summary_upto: NotRequired[int]
    turn_context: NotRequired[str | None]  # per-turn note (clock, memories, passages)
    shown_tools: NotRequired[list[str]]  # tools bound on the last model call, in order


class ApprovalResponse(TypedDict, total=False):
    decision: Literal["approve", "approve_session", "reject", "edit"]
    args: dict[str, Any]  # replacement arguments when decision == "edit"
    message: str  # optional reason, shown to the model on reject


@dataclass
class AgentConfig:
    max_steps: int = 15
    timezone: str = "UTC"
    tool_result_max_chars: int = 30_000
    planner: PlannerMode = "off"
    reflect: bool = False
    context_budget_tokens: int = 0  # 0 = send the whole conversation
    recall_k: int = 5
    doc_passages_k: int = 4  # passages auto-retrieved per message from attached documents
    # Keep earlier turns' tools bound (up to this many) so the prompt prefix stays identical
    # and the model server can reuse its cache of the conversation. 0 = select afresh each call.
    sticky_tools_max: int = 24


@dataclass
class _Planned:
    call: ToolCall
    spec: ToolSpec | None
    decision: Decision | None
    error: str | None = None
    meta: bool = False  # handled by the agent itself (find_tools), not an MCP server


def with_context(messages: list[AnyMessage], context: str) -> list[AnyMessage]:
    """Insert the per-turn context note right after the message that started the turn.

    Everything before it (system prompt, tools, earlier turns) is then identical from one turn
    to the next, so the model server can reuse its cache of it."""
    start = turn_start(messages)
    at = start + 1 if messages and is_user_message(messages[start]) else 0
    return [*messages[:at], note(context), *messages[at:]]


def announces_unfinished_work(message: AIMessage) -> bool:
    """True when a reply ends by promising an action instead of performing it."""
    text = message.content if isinstance(message.content, str) else ""
    tail = text.strip()[-400:]
    if not tail or tail.endswith("?"):  # a question to the user is a legitimate stop
        return False
    return bool(_INTENT.search(tail))


def _turn_query(turn: list[AnyMessage]) -> str:
    """What the current turn is about: the user's request plus the latest assistant text."""
    parts = [str(turn[0].content)] if turn else []
    for m in reversed(turn[1:]):
        if isinstance(m, AIMessage) and isinstance(m.content, str) and m.content.strip():
            parts.append(m.content)
            break
    return "\n".join(parts)[:3000]


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _call_key(name: str, args: dict[str, Any]) -> str:
    return name + json.dumps(args, sort_keys=True, default=str)


def _doc_line(d: Any) -> str:
    if d.status == "ready":
        return f"{d.filename} ({d.pages} pages)"
    state = "still processing" if d.status == "processing" else f"failed: {d.error or ''}"
    return f"{d.filename} ({state})"


def build_agent(
    model: BaseChatModel,
    hub: MCPHub,
    policy: PolicyEngine,
    config: AgentConfig | None = None,
    checkpointer: Checkpointer = None,
    audit: AuditSink | None = None,
    selector: ToolSelector | None = None,
    memory: MemoryStore | None = None,
    documents: DocumentLibrary | None = None,
    models: Callable[[str | None], BaseChatModel] | None = None,
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    """`models` resolves the model a run asks for (configurable "model", "provider:model");
    without it, or when a run names none, `model` is used."""
    cfg = config or AgentConfig()

    def chat_model(config: RunnableConfig) -> BaseChatModel:
        name = config.get("configurable", {}).get("model")
        return models(name) if (models is not None and name) else model

    window = ContextWindow(model, cfg.context_budget_tokens) if cfg.context_budget_tokens else None

    def usable_specs(config: RunnableConfig) -> list[ToolSpec]:
        # Read live, so servers added at runtime are usable; hide accounts of other users.
        user_id = config.get("configurable", {}).get("user_id")
        return [s for s in hub.list_tools() if hub.can_use(s.server, user_id)]

    async def visible_tools(
        state: AgentState, config: RunnableConfig
    ) -> tuple[list[ToolSpec], bool]:
        specs = usable_specs(config)
        if selector is None or not selector.active(specs):
            return specs, False
        turn = current_turn(state["messages"])
        used = {c["name"] for m in turn if isinstance(m, AIMessage) for c in m.tool_calls}
        keep = used | set(state.get("discovered_tools", []))
        chosen = await selector.select(
            specs,
            _turn_query(turn),
            keep,
            hub.server_descriptions(),
            hub.core_tools(),
            shown=state.get("shown_tools") or [],
            sticky_max=cfg.sticky_tools_max,
        )
        return chosen, True

    # ------------------------------------------------------------------ nodes
    async def prepare(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Once per user turn: recall memories, maybe plan. Never fails the run."""
        request = str(current_turn(state["messages"])[0].content) if state["messages"] else ""
        out: dict[str, Any] = {
            "plan": None,
            "memories": [],
            "reflections": 0,
            "documents": [],
            "doc_passages": [],
        }
        if documents is not None and (tid := config.get("configurable", {}).get("thread_id")):
            try:
                uid = config.get("configurable", {}).get("user_id")
                attached = await documents.catalog(uid, str(tid))
                out["documents"] = [_doc_line(d) for d in attached]
                ready = [d.id for d in attached if d.status == "ready"]
                if ready and request:
                    # Retrieve for every message: small models often skip the search tool and
                    # then wrongly claim the document doesn't cover something.
                    started = time.perf_counter()
                    hits = await documents.search(uid, request, ready, k=cfg.doc_passages_k)
                    out["doc_passages"] = [f"[{h.cite}]\n{h.text}" for h in hits]
                    if audit is not None:  # visible in the activity views like a tool call
                        configurable = config.get("configurable", {})
                        await audit(
                            {
                                "user_id": uid,
                                "thread_id": str(tid),
                                "tool_call_id": f"auto-{uuid.uuid4()}",
                                "server": "documents",
                                "tool": AUTO_RETRIEVAL,
                                "risk": "read",
                                "decision": "auto",
                                "status": "success",
                                "duration_ms": _ms(started),
                                "args": {"query": request[:300], "found": [h.cite for h in hits]},
                                "error": None,
                                "run_id": configurable.get("run_id"),
                            }
                        )
            except Exception as exc:
                log.warning("documents_lookup_failed", error=str(exc)[:200])
        if memory is not None and request:
            try:
                user_id = config.get("configurable", {}).get("user_id")
                found = await memory.recall(user_id, request, k=cfg.recall_k)
                out["memories"] = [m.text for m in found]
            except Exception as exc:
                log.warning("memory_recall_failed", error=str(exc)[:200])
        if cfg.planner == "always" or (cfg.planner == "auto" and looks_multistep(request)):
            try:
                specs, _ = await visible_tools(state, config)
                names = [f"{s.qualified_name}: {s.description[:80]}" for s in specs]
                out["plan"] = await make_plan(chat_model(config), request, names)
                log.info("plan_made", steps=(out["plan"] or "").count("\n") + 1)
            except Exception as exc:
                log.warning("planner_failed", error=str(exc)[:200])
        out["turn_context"] = build_turn_context(
            memories=out["memories"],
            plan=out["plan"],
            documents=out["documents"],
            doc_passages=out["doc_passages"],
        )
        return out

    async def agent(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        steps = state.get("steps", 0)
        specs, partial = await visible_tools(state, config)
        tool_defs = [to_llm_tool(s) for s in specs]
        if partial:
            tool_defs.append(find_tools_definition())
        base = chat_model(config)
        llm = base.bind_tools(tool_defs) if tool_defs else base
        prepared = (
            await window.prepare(dict(state), base)
            if window
            else Prepared(state["messages"], state.get("summary"), {})
        )
        servers = {s.server for s in specs}
        system = SystemMessage(
            build_system_prompt(
                {k: v for k, v in hub.server_instructions().items() if k in servers},
                timezone=cfg.timezone,
                partial_tools=partial,
                summary=prepared.summary,
            )
        )
        context = state.get("turn_context")
        history = with_context(prepared.messages, context) if context else prepared.messages
        messages: list[AnyMessage] = [system, *history]
        if steps >= cfg.max_steps - 1:
            messages.append(
                note(
                    "[system] Step budget almost exhausted. Do not call more tools; answer now "
                    "with what you have and say what remains undone."
                )
            )
        response = await llm.ainvoke(messages, config)
        return {
            "messages": [response],
            "steps": steps + 1,
            "shown_tools": [s.qualified_name for s in specs],
            **prepared.updates,
        }

    async def tools(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        configurable = config.get("configurable", {})
        # Who is calling, for in-process tool sets (inherited by the call tasks below).
        tool_context.set(ToolContext(configurable.get("user_id"), configurable.get("thread_id")))
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        session_ok = set(state.get("session_approvals", []))

        # Count identical calls earlier in this turn (excluding the current AI message).
        seen: dict[str, int] = {}
        for m in current_turn(state["messages"][:-1]):
            if isinstance(m, AIMessage):
                for c in m.tool_calls:
                    k = _call_key(c["name"], c["args"])
                    seen[k] = seen.get(k, 0) + 1

        planned: list[_Planned] = []
        for call in last.tool_calls:
            if call["name"] == FIND_TOOLS and selector is not None:
                planned.append(_Planned(call, None, None, meta=True))
                continue
            try:
                spec = hub.get_tool(call["name"])
                if not hub.can_use(spec.server, configurable.get("user_id")):
                    raise ToolNotFoundError(call["name"])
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

        # A write issued in the same step as reads usually depends on their results, which the
        # model hasn't seen yet (it then writes placeholders). Hold the write back.
        def is_read(p: _Planned) -> bool:
            return p.decision is not None and p.decision.risk == Risk.READ

        reads = [p for p in planned if p.spec and not p.error and is_read(p)]
        if reads:
            for p in planned:
                if p.spec and not p.error and not is_read(p):
                    p.error = (
                        "Not executed: this action was requested in the same step as "
                        f"{', '.join(r.call['name'] for r in reads)}. Wait for those results, "
                        "then call it again with arguments based on them."
                    )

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
        discovered = set(state.get("discovered_tools", []))

        async def find_tools(p: _Planned) -> ToolMessage:
            assert selector is not None
            query = str(p.call["args"].get("query", ""))
            usable = [
                s for s in hub.list_tools() if hub.can_use(s.server, configurable.get("user_id"))
            ]
            ranked = (await selector.rank(usable, query, hub.server_descriptions()))[:8]
            discovered.update(s.qualified_name for s in ranked)
            lines = [f"- {s.qualified_name}: {s.description[:160]}" for s in ranked]
            return ToolMessage(
                "These tools are now available:\n" + "\n".join(lines),
                tool_call_id=p.call["id"] or "",
                name=FIND_TOOLS,
            )

        async def run(p: _Planned) -> ToolMessage:
            call_id = p.call["id"] or ""
            name = p.call["name"]
            args = p.call["args"]
            label = "auto"
            if p.meta:
                return await find_tools(p)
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
                    "run_id": configurable.get("run_id"),
                }
            )

        messages = await asyncio.gather(*(run(p) for p in planned))
        return {
            "messages": list(messages),
            "session_approvals": sorted(new_session_ok),
            "discovered_tools": sorted(discovered),
        }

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

    async def nudge(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        if is_empty_reply(last) and last.id:
            log.info("empty_reply_retry")
            # Drop the empty message (it would show as a blank bubble) and ask again.
            return {
                "messages": [RemoveMessage(id=last.id), note(EMPTY_NUDGE)],
                "nudges": state.get("nudges", 0) + 1,
            }
        return {"messages": [note(NUDGE)], "nudges": state.get("nudges", 0) + 1}

    async def give_up(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        reply = AIMessage(
            "Sorry, I couldn't produce an answer to that (the model returned an empty reply). "
            "Please try rephrasing the question."
        )
        return {"messages": [RemoveMessage(id=last.id), reply] if last.id else [reply]}

    async def check(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Reflection: is the answer complete? If not, send the agent back once."""
        used = state.get("reflections", 0) + 1
        try:
            verdict = await reflect(chat_model(config), current_turn(state["messages"]))
        except Exception as exc:
            log.warning("reflect_failed", error=str(exc)[:200])
            return {"reflections": used}
        log.info("reflected", complete=verdict.complete)
        if verdict.complete or not verdict.missing.strip():
            return {"reflections": used}
        return {
            "reflections": used,
            "messages": [
                note(
                    "[system] A review of your answer found this gap: "
                    f"{verdict.missing.strip()[:500]}\nIf it is real, continue working (call tools "
                    "if needed) and then give the complete final answer. If the answer was "
                    "already complete, repeat it briefly."
                )
            ],
        }

    # ------------------------------------------------------------------ edges
    def route(
        state: AgentState,
    ) -> Literal["tools", "limit", "nudge", "give_up", "reflect", "__end__"]:
        last = state["messages"][-1]
        steps = state.get("steps", 0)
        if isinstance(last, AIMessage) and last.tool_calls:
            return "limit" if steps >= cfg.max_steps else "tools"
        if not isinstance(last, AIMessage) or steps >= cfg.max_steps - 1:
            return "__end__"
        if state.get("nudges", 0) < MAX_NUDGES and (
            is_empty_reply(last) or announces_unfinished_work(last)
        ):
            return "nudge"
        if is_empty_reply(last):
            return "give_up"
        if (
            cfg.reflect
            and state.get("reflections", 0) < MAX_REFLECTIONS
            and any(isinstance(m, ToolMessage) for m in current_turn(state["messages"]))
        ):
            return "reflect"
        return "__end__"

    def after_reflect(state: AgentState) -> Literal["agent", "__end__"]:
        return "agent" if isinstance(state["messages"][-1], HumanMessage) else "__end__"

    graph = StateGraph(AgentState)
    graph.add_node("prepare", prepare)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("limit", limit)
    graph.add_node("nudge", nudge)
    graph.add_node("give_up", give_up)
    graph.add_node("reflect", check)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "agent")
    graph.add_conditional_edges("agent", route)
    graph.add_edge("tools", "agent")
    graph.add_edge("limit", END)
    graph.add_edge("nudge", "agent")
    graph.add_edge("give_up", END)
    graph.add_conditional_edges("reflect", after_reflect)
    return graph.compile(checkpointer=checkpointer, name="nexus")
