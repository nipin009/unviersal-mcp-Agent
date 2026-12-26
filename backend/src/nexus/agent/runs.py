"""Runs the agent for API requests and translates LangGraph streams into UI events.

A run executes in its own task, decoupled from the HTTP request: if the client disconnects,
the run still completes and its state is checkpointed, so reloading the thread shows the
result (or the pending approval). One run per thread at a time.

Event types (each a dict with "type"):
  run_started · token{text, message_id} · tool_call{id, name, args, server, risk}
  tool_result{tool_call_id, name, status, content, images, payment, cards, map} · message{message}
  approval_required{requests} · error{message} · done{status}
  phase{phase}: what the agent is doing (preparing · thinking · tools · checking ·
  compacting), sent when it changes; a truer status before the first token
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    AnyMessage,
    RemoveMessage,
    ToolMessage,
)
from langgraph.types import Command
from opentelemetry.trace import Status, StatusCode

from nexus.agent.context import is_user_message, text_of
from nexus.agent.graph import AgentState
from nexus.api.serialize import (
    message_text,
    serialize_message,
    tool_cards,
    tool_images,
    tool_map,
    tool_payment,
)
from nexus.mcp.hub import MCPHub, ToolNotFoundError
from nexus.observability.logging import get_logger
from nexus.observability.tracing import RunMetrics, content, run_span
from nexus.security.policy import PolicyEngine

log = get_logger(__name__)

TOOL_RESULT_PREVIEW = 2000


# Graph node -> phase shown to the user (other nodes are too quick to mention).
PHASES = {
    "prepare": "preparing",
    "agent": "thinking",
    "tools": "tools",
    "reflect": "checking",
    "compact": "compacting",
}


class RunConflictError(RuntimeError):
    pass


class RunStore(Protocol):
    async def start(
        self, run_id: str, thread_id: str, user_id: str | None, kind: str, input: str | None = None
    ) -> None: ...
    async def finish(self, run_id: str, status: str, metrics: dict[str, Any]) -> None: ...


def _summary_input(inp: Any) -> str:
    """One line describing what started the run, for the conversations view."""
    if isinstance(inp, Command):
        decisions = inp.resume if isinstance(inp.resume, dict) else {}
        kinds = [str(d.get("decision", "?")) for d in decisions.values() if isinstance(d, dict)]
        return "Approval response: " + (", ".join(kinds) or "none")
    text = _input_text(inp)
    return (text if isinstance(text, str) else str(text))[:2000]


def _input_text(inp: Any) -> Any:
    if isinstance(inp, Command):
        return {"resume": inp.resume}
    msgs = inp.get("messages", []) if isinstance(inp, dict) else []
    return msgs[-1].get("content") if msgs and isinstance(msgs[-1], dict) else str(inp)[:2000]


def public_error(error: str, *, admin: bool) -> str:
    """What the user is told. Only an admin sees the details, which can name hosts, paths, the
    API project and its quota."""
    if re.search(r"RESOURCE_EXHAUSTED|\b429\b|rate.?limit", error, re.IGNORECASE):
        return (
            "The AI model is getting too many requests right now. Please wait a minute and try "
            "again."
        )
    return error if admin else "Hugo couldn't finish this answer. Please try again in a moment."


class RunManager:
    def __init__(
        self,
        agent: Any,
        hub: MCPHub,
        policy: PolicyEngine,
        on_complete: Callable[[str | None, str], None] | None = None,
        run_store: RunStore | None = None,
        max_active: int = 0,
    ) -> None:
        self.agent = agent
        self.run_store = run_store
        self.on_complete = on_complete  # (user_id, thread_id) after a completed run
        self.hub = hub
        self.policy = policy
        # Runs beyond `max_active` (0: no limit) wait for one to finish.
        self._slots = asyncio.Semaphore(max_active) if max_active > 0 else contextlib.nullcontext()
        self._active: dict[str, asyncio.Task[None]] = {}
        # Per thread: work done after a reply (summary, prompt prewarm), cancelled by the next
        # message.
        self._after: dict[str, asyncio.Task[None]] = {}
        self._stopping: set[str] = set()  # threads whose run the user asked to stop

    def is_running(self, thread_id: str) -> bool:
        task = self._active.get(thread_id)
        return task is not None and not task.done()

    def stop(self, thread_id: str) -> bool:
        """Stop the thread's run at once (the user's Stop button). False if none is running.
        The conversation keeps what was said so far and is left ready for the next message."""
        task = self._active.get(thread_id)
        if task is None or task.done():
            return False
        self._stopping.add(thread_id)
        task.cancel()
        return True

    async def shutdown(self) -> None:
        tasks = [t for t in [*self._active.values(), *self._after.values()] if not t.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def start(
        self,
        thread_id: str,
        user_id: str,
        inp: Any,
        model: str | None = None,
        after_turn: bool = True,
    ) -> AsyncIterator[dict[str, Any]]:
        """Start a run and return its event stream. Raises RunConflictError synchronously.
        `after_turn=False` skips the after-reply work (for runs nobody will reply to)."""
        if self.is_running(thread_id):
            raise RunConflictError(f"thread {thread_id} already has a run in progress")
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        after = self._after.pop(thread_id, None)
        if after is not None and not after.done():
            after.cancel()  # the user is faster: the run waits for it to stop (see _execute)
        task = asyncio.create_task(
            self._execute(thread_id, user_id, inp, queue, model, after, after_turn),
            name=f"run:{thread_id}",
        )
        self._active[thread_id] = task
        task.add_done_callback(lambda t: self._forget(thread_id, t))
        return self._drain(queue)

    def busy(self) -> bool:
        return bool(self._active)

    def _forget(self, thread_id: str, task: asyncio.Task[None]) -> None:
        if self._active.get(thread_id) is task:
            del self._active[thread_id]
            self._stopping.discard(thread_id)  # a stop that came too late

    @staticmethod
    async def _drain(queue: asyncio.Queue[dict[str, Any] | None]) -> AsyncIterator[dict[str, Any]]:
        while (event := await queue.get()) is not None:
            yield event

    async def _execute(
        self,
        thread_id: str,
        user_id: str,
        inp: Any,
        queue: asyncio.Queue[dict[str, Any] | None],
        model: str | None = None,
        after: asyncio.Task[None] | None = None,
        after_turn: bool = True,
    ) -> None:
        if after is not None:
            await asyncio.gather(after, return_exceptions=True)
        run_id = str(uuid.uuid4())
        kind = "approval" if isinstance(inp, Command) else "message"
        counts: dict[str, Any] = {
            "tool_calls": 0,
            "tool_errors": 0,
            "output": None,
            "partial": "",  # the answer being streamed, kept if the user stops it
        }
        error: str | None = None
        status = "completed"
        emit = queue.put_nowait
        if self.run_store is not None:
            await self.run_store.start(run_id, thread_id, user_id, kind, _summary_input(inp))
        emit({"type": "run_started", "thread_id": thread_id, "run_id": run_id})
        with run_span(
            "agent.run",
            {
                "openinference.span.kind": "AGENT",
                "nexus.run_id": run_id,
                "nexus.run_kind": kind,
                "session.id": thread_id,  # Phoenix groups a conversation's traces by session
                "user.id": user_id,
                "input.value": content(_input_text(inp)),
            },
        ) as span:
            metrics = RunMetrics(parent=span)
            config = {
                "configurable": {
                    "thread_id": thread_id,
                    "user_id": user_id,
                    "run_id": run_id,
                    "model": model,  # "provider:model" chosen for the conversation, or default
                },
                "recursion_limit": 200,
                "callbacks": [metrics],
            }
            stopped_by_user = False
            try:
                await self.hub.open_accounts(user_id)  # their Gmail, Drive ... if signed in
                async with self._slots:
                    status = await self._stream(inp, config, emit, counts)
            except asyncio.CancelledError:
                status = "cancelled"
                if thread_id not in self._stopping:
                    raise  # shutting down
                self._stopping.discard(thread_id)
                stopped_by_user = True
                try:
                    stopped = await self._close_stopped(thread_id, counts.pop("partial"))
                    emit({"type": "message", "message": serialize_message(stopped)})
                except Exception:
                    log.exception("run_stop_cleanup_failed", thread_id=thread_id)
            except Exception as exc:
                status, error = "error", f"{type(exc).__name__}: {exc}"
                log.exception("run_failed", thread_id=thread_id)
                span.record_exception(exc)
                admin = self.hub.is_admin(user_id)
                emit({"type": "error", "message": public_error(error, admin=admin)})
            finally:
                span.set_attribute("nexus.status", status)
                if status == "error":
                    span.set_status(Status(StatusCode.ERROR, error or ""))
                counts.pop("partial", None)
                trace_id = format(span.get_span_context().trace_id, "032x")
                try:  # bookkeeping must never leave the client's stream open
                    if self.run_store is not None:
                        await self.run_store.finish(
                            run_id,
                            status,
                            {**metrics.as_dict(), **counts, "error": error, "trace_id": trace_id},
                        )
                except Exception:
                    log.exception("run_record_failed", run_id=run_id)
                emit({"type": "done", "status": status})
                queue.put_nowait(None)
                if status == "completed" and self.on_complete is not None:
                    self.on_complete(user_id, thread_id)
                # A stopped run leaves a finished conversation too: prepare the next message.
                if (status == "completed" or stopped_by_user) and after_turn:
                    self._schedule_after_turn(thread_id, user_id, model)

    async def _close_stopped(self, thread_id: str, partial: str) -> AIMessage:
        """Leave a stopped conversation finished and well-formed: tool calls that never ran get
        a result (models reject unanswered calls), and the answer so far is kept."""
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await self.agent.aget_state(config)
        messages: list[AnyMessage] = list((snapshot.values or {}).get("messages", []))
        updates: list[AnyMessage] = []
        last = messages[-1] if messages else None
        if isinstance(last, AIMessage) and last.tool_calls:
            updates += [
                ToolMessage(
                    "Not run: the user stopped the request.",
                    tool_call_id=c["id"] or "",
                    name=c["name"],
                    status="error",
                )
                for c in last.tool_calls
            ]
        text = partial.strip()
        stopped = AIMessage(f"{text}\n\n_(stopped)_" if text else "_(stopped)_")
        updates.append(stopped)
        # As the `compact` node, whose only edge leads to the end: the run is over.
        await self.agent.aupdate_state(config, {"messages": updates}, as_node="compact")
        return stopped

    def _schedule_after_turn(self, thread_id: str, user_id: str, model: str | None) -> None:
        work = getattr(self.agent, "nexus_after_turn", None)
        if work is None:
            return
        config = {"configurable": {"thread_id": thread_id, "user_id": user_id, "model": model}}

        async def run() -> None:
            try:
                await work(config)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # an optimization: never surfaces to the user
                log.warning("after_turn_failed", thread_id=thread_id, error=str(exc)[:200])

        task = asyncio.create_task(run(), name=f"after:{thread_id}")
        self._after[thread_id] = task
        task.add_done_callback(
            lambda t: self._after.pop(thread_id, None) if self._after.get(thread_id) is t else None
        )

    async def _stream(
        self,
        inp: Any,
        config: dict[str, Any],
        emit: Callable[[dict[str, Any]], None],
        counts: dict[str, Any],
    ) -> str:
        status = "completed"
        phase = None
        async for mode, chunk in self.agent.astream(
            inp, config, stream_mode=["messages", "updates", "tasks"]
        ):
            if mode == "tasks":
                # A task's start carries "input", its end "result": only starts change the phase.
                if "input" in chunk and (p := PHASES.get(chunk.get("name", ""))) and p != phase:
                    phase = p
                    emit({"type": "phase", "phase": p})
                continue
            if mode == "messages":
                msg, meta = chunk
                if (
                    isinstance(msg, AIMessageChunk)
                    and meta.get("langgraph_node") == "agent"
                    and (text := message_text(msg.content))
                ):
                    emit({"type": "token", "text": text, "message_id": msg.id})
                    counts["partial"] += text
                continue
            for node, update in chunk.items():
                if node == "__interrupt__":
                    status = "awaiting_approval"
                    emit({"type": "approval_required", "requests": update[0].value["requests"]})
                elif isinstance(update, dict):
                    if node == "agent":
                        counts["partial"] = ""  # that answer is saved now
                    if node in ("nudge", "give_up"):  # a faulty answer, already streamed
                        for m in update.get("messages", []):
                            if isinstance(m, RemoveMessage):
                                emit({"type": "message_removed", "id": m.id})
                    for event in self._translate(
                        update.get("messages", []), config["configurable"].get("user_id")
                    ):
                        if event["type"] == "message" and event["message"].get("content"):
                            counts["output"] = str(event["message"]["content"])[:4000]
                        if event["type"] == "tool_result":
                            counts["tool_calls"] += 1
                            counts["tool_errors"] += event["status"] == "error"
                        emit(event)
        return status

    def _translate(self, messages: list[Any], user_id: str | None = None) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for m in messages:
            if isinstance(m, AIMessage):
                for c in m.tool_calls:
                    events.append({"type": "tool_call", **self._describe_call(c, user_id)})
                serialized = serialize_message(m)
                if serialized:
                    events.append({"type": "message", "message": serialized})
            elif isinstance(m, ToolMessage):
                text = message_text(m.content)
                events.append(
                    {
                        "type": "tool_result",
                        "tool_call_id": m.tool_call_id,
                        "name": m.name,
                        "status": m.status,
                        "content": text[:TOOL_RESULT_PREVIEW],
                        "truncated": len(text) > TOOL_RESULT_PREVIEW,
                        "images": tool_images(m),
                        "payment": tool_payment(m),
                        "cards": tool_cards(m),
                        "map": tool_map(m),
                        "own_data": m.status != "error" and self.hub.reads_own_data(m.name or ""),
                    }
                )
        return events

    def _describe_call(self, call: Any, user_id: str | None) -> dict[str, Any]:
        info: dict[str, Any] = {"id": call["id"], "name": call["name"], "args": call["args"]}
        try:
            spec = self.hub.get_tool(call["name"], user_id)
            info |= {"server": spec.server, "risk": self.policy.decide(spec).risk.value}
        except ToolNotFoundError:
            info |= {"server": None, "risk": None}
        return info


async def pending_approval(agent: Any, thread_id: str) -> dict[str, Any] | None:
    """The open approval request for a thread, if its run is paused on one."""
    state = await agent.aget_state({"configurable": {"thread_id": thread_id}})
    for intr in state.interrupts or ():
        value = getattr(intr, "value", None)
        if isinstance(value, dict) and value.get("type") == "approval_request":
            return value
    return None


async def rewind_last_turn(agent: Any, thread_id: str) -> str | None:
    """Remove the last user message and everything after it (to regenerate the answer, or
    send an edited message instead); returns that message's text, None if there is none.
    A pending approval of that turn is dropped too."""
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = await agent.aget_state(config)
    values = snapshot.values or {}
    messages: list[AnyMessage] = list(values.get("messages", []))
    start = next(
        (i for i in range(len(messages) - 1, -1, -1) if is_user_message(messages[i])), None
    )
    if start is None:
        return None
    text = text_of(messages[start])
    updates: dict[str, Any] = {
        "messages": [RemoveMessage(id=m.id) for m in messages[start:] if m.id]
    }
    if values.get("summary_upto", 0) > start:
        updates["summary_upto"] = start
    # As the `compact` node, whose only edge leads to the end: the conversation is finished.
    await agent.aupdate_state(config, updates, as_node="compact")
    return text


async def thread_messages(agent: Any, thread_id: str) -> list[Any]:
    state = await agent.aget_state({"configurable": {"thread_id": thread_id}})
    values: AgentState = state.values or {}  # type: ignore[assignment]
    return list(values.get("messages", []))
