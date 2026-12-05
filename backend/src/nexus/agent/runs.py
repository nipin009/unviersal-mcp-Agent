"""Runs the agent for API requests and translates LangGraph streams into UI events.

A run executes in its own task, decoupled from the HTTP request: if the client disconnects,
the run still completes and its state is checkpointed, so reloading the thread shows the
result (or the pending approval). One run per thread at a time.

Event types (each a dict with "type"):
  run_started · token{text, message_id} · tool_call{id, name, args, server, risk}
  tool_result{tool_call_id, name, status, content} · message{message}
  approval_required{requests} · error{message} · done{status}
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from nexus.agent.graph import AgentState
from nexus.api.serialize import message_text, serialize_message
from nexus.mcp.hub import MCPHub, ToolNotFoundError
from nexus.observability.logging import get_logger
from nexus.security.policy import PolicyEngine

log = get_logger(__name__)

TOOL_RESULT_PREVIEW = 2000


class RunConflictError(RuntimeError):
    pass


class RunManager:
    def __init__(
        self,
        agent: Any,
        hub: MCPHub,
        policy: PolicyEngine,
        on_complete: Callable[[str | None, str], None] | None = None,
    ) -> None:
        self.agent = agent
        self.on_complete = on_complete  # (user_id, thread_id) after a completed run
        self.hub = hub
        self.policy = policy
        self._active: dict[str, asyncio.Task[None]] = {}

    def is_running(self, thread_id: str) -> bool:
        task = self._active.get(thread_id)
        return task is not None and not task.done()

    async def shutdown(self) -> None:
        tasks = [t for t in self._active.values() if not t.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def start(self, thread_id: str, user_id: str, inp: Any) -> AsyncIterator[dict[str, Any]]:
        """Start a run and return its event stream. Raises RunConflictError synchronously."""
        if self.is_running(thread_id):
            raise RunConflictError(f"thread {thread_id} already has a run in progress")
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        task = asyncio.create_task(
            self._execute(thread_id, user_id, inp, queue), name=f"run:{thread_id}"
        )
        self._active[thread_id] = task
        task.add_done_callback(lambda t: self._forget(thread_id, t))
        return self._drain(queue)

    def _forget(self, thread_id: str, task: asyncio.Task[None]) -> None:
        if self._active.get(thread_id) is task:
            del self._active[thread_id]

    @staticmethod
    async def _drain(queue: asyncio.Queue[dict[str, Any] | None]) -> AsyncIterator[dict[str, Any]]:
        while (event := await queue.get()) is not None:
            yield event

    async def _execute(
        self, thread_id: str, user_id: str, inp: Any, queue: asyncio.Queue[dict[str, Any] | None]
    ) -> None:
        config = {
            "configurable": {"thread_id": thread_id, "user_id": user_id},
            "recursion_limit": 200,
        }
        status = "completed"
        emit = queue.put_nowait
        emit({"type": "run_started", "thread_id": thread_id})
        try:
            async for mode, chunk in self.agent.astream(
                inp, config, stream_mode=["messages", "updates"]
            ):
                if mode == "messages":
                    msg, meta = chunk
                    if (
                        isinstance(msg, AIMessageChunk)
                        and meta.get("langgraph_node") == "agent"
                        and (text := message_text(msg.content))
                    ):
                        emit({"type": "token", "text": text, "message_id": msg.id})
                    continue
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        status = "awaiting_approval"
                        emit({"type": "approval_required", "requests": update[0].value["requests"]})
                    elif isinstance(update, dict):
                        for event in self._translate(update.get("messages", [])):
                            emit(event)
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as exc:
            status = "error"
            log.exception("run_failed", thread_id=thread_id)
            emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            emit({"type": "done", "status": status})
            queue.put_nowait(None)
            if status == "completed" and self.on_complete is not None:
                self.on_complete(user_id, thread_id)

    def _translate(self, messages: list[Any]) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for m in messages:
            if isinstance(m, AIMessage):
                for c in m.tool_calls:
                    events.append({"type": "tool_call", **self._describe_call(c)})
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
                    }
                )
        return events

    def _describe_call(self, call: Any) -> dict[str, Any]:
        info: dict[str, Any] = {"id": call["id"], "name": call["name"], "args": call["args"]}
        try:
            spec = self.hub.get_tool(call["name"])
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


async def thread_messages(agent: Any, thread_id: str) -> list[Any]:
    state = await agent.aget_state({"configurable": {"thread_id": thread_id}})
    values: AgentState = state.values or {}  # type: ignore[assignment]
    return list(values.get("messages", []))
