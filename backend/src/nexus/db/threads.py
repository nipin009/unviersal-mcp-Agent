"""Conversation threads (metadata only; messages live in LangGraph checkpoints)."""

from __future__ import annotations

import uuid
from typing import Any

from nexus.db.pool import Pool

COLS = "id, title, created_at, updated_at"


async def create_thread(pool: Pool, user_id: uuid.UUID, title: str | None = None) -> dict[str, Any]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"INSERT INTO threads (user_id, title) VALUES (%s, COALESCE(%s, 'New conversation')) "
            f"RETURNING {COLS}",
            (user_id, title),
        )
        row = await cur.fetchone()
    assert row is not None
    return dict(row)


async def list_threads(pool: Pool, user_id: uuid.UUID, limit: int = 50) -> list[dict[str, Any]]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {COLS} FROM threads WHERE user_id = %s ORDER BY updated_at DESC LIMIT %s",
            (user_id, limit),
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
    pool: Pool, thread_id: uuid.UUID, *, title: str | None = None
) -> dict[str, Any] | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"UPDATE threads SET title = COALESCE(%s, title), updated_at = now() "
            f"WHERE id = %s RETURNING {COLS}",
            (title, thread_id),
        )
        row = await cur.fetchone()
    return dict(row) if row else None


async def delete_thread(pool: Pool, thread_id: uuid.UUID) -> None:
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM threads WHERE id = %s", (thread_id,))


async def thread_audit(pool: Pool, thread_id: uuid.UUID, limit: int = 200) -> list[dict[str, Any]]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT at, tool_call_id, server, tool, risk, decision, status, duration_ms, args, "
            "error FROM audit_log WHERE thread_id = %s ORDER BY at LIMIT %s",
            (thread_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]
