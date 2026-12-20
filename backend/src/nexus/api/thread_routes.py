from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.sse import KEEPALIVE_COMMENT, EventSourceResponse, format_sse_event
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from nexus.agent.graph import ApprovalResponse
from nexus.agent.runs import (
    RunConflictError,
    pending_approval,
    rewind_last_turn,
    thread_messages,
)
from nexus.api.deps import owned_thread, pool, runs, runtime
from nexus.api.serialize import serialize_messages
from nexus.db import threads as store
from nexus.runtime import Runtime
from nexus.security.auth import CurrentUser, User

router = APIRouter(prefix="/threads", tags=["threads"])


class ThreadCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=200)  # "provider:model"; None = default


class ThreadPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    # Set to switch the conversation's model; null switches back to the default.
    model: str | None = Field(default=None, max_length=200)


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=50_000)


class RetryIn(BaseModel):
    # The edited message; leave out to send the same message again (regenerate the answer).
    content: str | None = Field(default=None, min_length=1, max_length=50_000)


class ApprovalsIn(BaseModel):
    decisions: dict[str, ApprovalResponse]


@router.get("")
async def list_threads(
    user: CurrentUser, request: Request, q: str | None = None
) -> list[dict[str, Any]]:
    """Latest conversations; `q` searches titles, messages and answers."""
    return await store.list_threads(pool(request), user.id, q=(q or "")[:200])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_thread(body: ThreadCreate, user: CurrentUser, request: Request) -> dict[str, Any]:
    model = _checked_model(request, body.model) if body.model else None
    return await store.create_thread(pool(request), user.id, body.title, model)


@router.get("/{thread_id}")
async def get_thread(thread_id: uuid.UUID, user: CurrentUser, request: Request) -> dict[str, Any]:
    thread = await owned_thread(request, user, thread_id)
    rt = runtime(request)
    tid = str(thread_id)
    if thread.get("unread"):  # opened: seen
        await store.set_unread(pool(request), thread_id, False)
        thread["unread"] = False
    return {
        **thread,
        "messages": serialize_messages(await thread_messages(rt.agent, tid)),
        "pending_approval": await pending_approval(rt.agent, tid),
        "running": runs(request).is_running(tid),
    }


@router.patch("/{thread_id}")
async def rename_thread(
    thread_id: uuid.UUID, body: ThreadPatch, user: CurrentUser, request: Request
) -> dict[str, Any]:
    await owned_thread(request, user, thread_id)
    changes: dict[str, Any] = {"title": body.title}
    if "model" in body.model_fields_set:
        changes["model"] = _checked_model(request, body.model) if body.model else None
    updated = await store.update_thread(pool(request), thread_id, **changes)
    assert updated is not None
    return updated


@router.delete("/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_thread(thread_id: uuid.UUID, user: CurrentUser, request: Request) -> None:
    await owned_thread(request, user, thread_id)
    if runs(request).is_running(str(thread_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "a run is in progress")
    checkpointer = runtime(request).agent.checkpointer
    if isinstance(checkpointer, BaseCheckpointSaver):
        await checkpointer.adelete_thread(str(thread_id))
    await store.delete_thread(pool(request), thread_id)


@router.get("/{thread_id}/audit")
async def thread_audit(
    thread_id: uuid.UUID, user: CurrentUser, request: Request
) -> list[dict[str, Any]]:
    await owned_thread(request, user, thread_id)
    return await store.thread_audit(pool(request), thread_id)


# Streaming endpoints validate first and then return the stream, so errors (404/409/422)
# are real HTTP statuses instead of failures in the middle of a started event stream.
@router.post(
    "/{thread_id}/messages",
    responses={200: {"content": {"text/event-stream": {}}, "description": "Run events (SSE)"}},
)
async def send_message(
    thread_id: uuid.UUID, body: MessageIn, user: CurrentUser, request: Request
) -> EventSourceResponse:
    thread = await owned_thread(request, user, thread_id)
    await check_daily_limit(request, user)
    rt: Runtime = runtime(request)
    tid = str(thread_id)
    if await pending_approval(rt.agent, tid):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "answer the pending approval request before sending more"
        )
    title = None
    if thread["title"] == "New conversation":
        title = " ".join(body.content.split())[:60]
    response = _start(request, tid, str(user.id), rt.new_turn(body.content), thread.get("model"))
    await store.update_thread(pool(request), thread_id, title=title)
    return response


@router.post(
    "/{thread_id}/approvals",
    responses={200: {"content": {"text/event-stream": {}}, "description": "Run events (SSE)"}},
)
async def answer_approvals(
    thread_id: uuid.UUID, body: ApprovalsIn, user: CurrentUser, request: Request
) -> EventSourceResponse:
    thread = await owned_thread(request, user, thread_id)
    rt: Runtime = runtime(request)
    tid = str(thread_id)
    pending = await pending_approval(rt.agent, tid)
    if pending is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "no approval is pending for this thread")
    expected = {r["tool_call_id"] for r in pending["requests"]}
    if unknown := set(body.decisions) - expected:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown tool_call_id(s): {sorted(unknown)}"
        )
    decisions = dict(body.decisions)  # unanswered requests are treated as rejected by the agent
    return _start(request, tid, str(user.id), Command(resume=decisions), thread.get("model"))


@router.post(
    "/{thread_id}/retry",
    responses={200: {"content": {"text/event-stream": {}}, "description": "Run events (SSE)"}},
)
async def retry_last(
    thread_id: uuid.UUID, user: CurrentUser, request: Request, body: RetryIn | None = None
) -> EventSourceResponse:
    """Replace the last exchange: the last message is sent again (or `content` instead), and
    the old answer, its tool calls and any pending approval are removed."""
    thread = await owned_thread(request, user, thread_id)
    rt: Runtime = runtime(request)
    tid = str(thread_id)
    if runs(request).is_running(tid):
        raise HTTPException(status.HTTP_409_CONFLICT, "a run is in progress")
    await check_daily_limit(request, user)
    model = _checked_model(request, thread.get("model")) if thread.get("model") else None
    text = await rewind_last_turn(rt.agent, tid)
    if text is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "there is no message to send again")
    content = body.content if body and body.content else text
    return _start(request, tid, str(user.id), rt.new_turn(content), model)


@router.post("/{thread_id}/stop")
async def stop_run(thread_id: uuid.UUID, user: CurrentUser, request: Request) -> dict[str, Any]:
    """Stop the conversation's run (the Stop button); its stream ends with status cancelled."""
    await owned_thread(request, user, thread_id)
    if not runs(request).stop(str(thread_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "no run is in progress")
    return {"stopped": True}


KEEPALIVE_S = 15.0


async def check_daily_limit(request: Request, user: User) -> None:
    """429 when a non-admin user has used NEXUS_USER_DAILY_MESSAGES in the last 24 hours
    (every run but approval answers counts: messages, retries, scheduled tasks)."""
    limit = request.app.state.settings.user_daily_messages
    if limit <= 0 or user.is_admin:
        return
    async with pool(request).connection() as conn:
        cur = await conn.execute(
            "SELECT count(*) AS n FROM runs WHERE user_id = %s "
            "AND kind <> 'approval' AND started_at > now() - interval '24 hours'",
            (user.id,),
        )
        row = await cur.fetchone()
    if row and row["n"] >= limit:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"You have used all {limit} messages of this demo for the last 24 hours. "
            "Please come back later.",
        )


def _checked_model(request: Request, model: str | None) -> str | None:
    """A model id the conversation may use (None = the default); 409 with the reason if not."""
    registry = runtime(request).models
    if registry is None:
        return None
    try:
        checked = registry.check(model)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return None if checked == registry.default_id else checked


def _start(
    request: Request, tid: str, uid: str, inp: Any, model: str | None = None
) -> EventSourceResponse:
    # A model chosen earlier may have become unusable (API key removed): say so up front.
    model = _checked_model(request, model) if model else None
    try:
        stream = runs(request).start(tid, uid, inp, model)
    except RunConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return EventSourceResponse(_encode(stream), headers={"Cache-Control": "no-cache"})


async def _encode(stream: AsyncIterator[dict[str, Any]]) -> AsyncIterator[bytes]:
    """SSE-encode run events, with keep-alive comments while a long tool call runs."""
    it = aiter(stream)
    pending: asyncio.Task[dict[str, Any]] | None = None
    try:
        while True:
            pending = pending or asyncio.ensure_future(anext(it))
            done, _ = await asyncio.wait({pending}, timeout=KEEPALIVE_S)
            if not done:
                yield KEEPALIVE_COMMENT
                continue
            try:
                event = pending.result()
            except StopAsyncIteration:
                return
            pending = None
            yield format_sse_event(data_str=json.dumps(event, default=str), event=event["type"])
    finally:
        if pending and not pending.done():
            pending.cancel()  # client went away; the run itself keeps going
