"""Conversation threads (metadata only; messages live in LangGraph checkpoints)."""

from __future__ import annotations

import uuid
from typing import Any

from nexus.db.pool import Pool

COLS = "id, title, model, unread, created_at, updated_at"
_KEEP = object()  # update_thread: leave the model as it is


async def create_thread(
    pool: Pool, user_id: uuid.UUID, title: str | None = None, model: str | None = None
) -> dict[str, Any]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO threads (user_id, title, model) "
            f"VALUES (%s, COALESCE(%s, 'New conversation'), %s) RETURNING {COLS}",
            (user_id, title, model),
        )
        row = await cur.fetchone()
    assert row is not None
    return dict(row)


async def list_threads(
    pool: Pool, user_id: uuid.UUID, limit: int = 50, q: str | None = None
) -> list[dict[str, Any]]:
    """The user's latest conversations; with `q`, those whose title, messages or answers
    contain it (case-insensitive), from all time."""
    q = " ".join((q or "").split())
    if not q:
        async with pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {COLS} FROM threads WHERE user_id = %s ORDER BY updated_at DESC LIMIT %s",
                (user_id, limit),
            )
            return [dict(r) for r in await cur.fetchall()]
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {COLS} FROM threads t WHERE user_id = %s AND (title ILIKE %s OR EXISTS ("
            "SELECT 1 FROM runs r WHERE r.thread_id = t.id AND (r.input ILIKE %s "
            "OR r.output ILIKE %s))) ORDER BY updated_at DESC LIMIT %s",
            (user_id, like, like, like, limit),
        )
        return [dict(r) for r in await cur.fetchall()]


async def get_thread(pool: Pool, user_id: uuid.UUID, thread_id: uuid.UUID) -> dict[str, Any] | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {COLS} FROM threads WHERE id = %s AND user_id = %s", (thread_id, user_id)
        )
        row = await cur.fetchone()
    return dict(row) if row else None


async def update_thread(
    pool: Pool, thread_id: uuid.UUID, *, title: str | None = None, model: Any = _KEEP
) -> dict[str, Any] | None:
    """`model`: a "provider:model" id, None for the default model, or omitted to keep it."""
    keep = model is _KEEP
    async with pool.connection() as conn:
        cur = await conn.execute(
            "UPDATE threads SET title = COALESCE(%s, title), "
            "model = CASE WHEN %s THEN model ELSE %s END, updated_at = now() "
            f"WHERE id = %s RETURNING {COLS}",
            (title, keep, None if keep else model, thread_id),
        )
        row = await cur.fetchone()
    return dict(row) if row else None


async def set_unread(pool: Pool, thread_id: uuid.UUID | str, unread: bool) -> None:
    """Unread: something happened the user hasn't seen (a scheduled task finished); it moves
    the conversation to the top. Read again once the user opens it."""
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE threads SET unread = %s, "
            "updated_at = CASE WHEN %s THEN now() ELSE updated_at END WHERE id = %s",
            (unread, unread, thread_id),
        )


async def delete_thread(pool: Pool, thread_id: uuid.UUID) -> None:
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM threads WHERE id = %s", (thread_id,))


async def thread_audit(pool: Pool, thread_id: uuid.UUID, limit: int = 200) -> list[dict[str, Any]]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            # the latest `limit` calls, oldest first
            "SELECT * FROM (SELECT at, tool_call_id, server, tool, risk, decision, status, "
            "duration_ms, args, error FROM audit_log WHERE thread_id = %s "
            "ORDER BY at DESC LIMIT %s) recent ORDER BY at",
            (thread_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]
