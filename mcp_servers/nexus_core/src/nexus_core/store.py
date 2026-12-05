"""Postgres persistence for notes and tasks (schema `nexus_core`)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row

SCHEMA_SQL = """
CREATE SCHEMA IF NOT EXISTS nexus_core;
CREATE TABLE IF NOT EXISTS nexus_core.notes (
    id          BIGSERIAL PRIMARY KEY,
    owner       TEXT NOT NULL DEFAULT 'default',
    title       TEXT NOT NULL,
    content     TEXT NOT NULL,
    tags        TEXT[] NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    tsv tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', title), 'A') ||
        setweight(to_tsvector('english', content), 'B')
    ) STORED
);
CREATE INDEX IF NOT EXISTS notes_tsv_idx ON nexus_core.notes USING gin (tsv);
CREATE INDEX IF NOT EXISTS notes_owner_idx ON nexus_core.notes (owner, updated_at DESC);
CREATE TABLE IF NOT EXISTS nexus_core.tasks (
    id           BIGSERIAL PRIMARY KEY,
    owner        TEXT NOT NULL DEFAULT 'default',
    title        TEXT NOT NULL,
    details      TEXT NOT NULL DEFAULT '',
    due_at       TIMESTAMPTZ,
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS tasks_owner_idx ON nexus_core.tasks (owner, status, due_at);
"""

NOTE_COLS = "id, title, content, tags, created_at::text, updated_at::text"
TASK_COLS = "id, title, details, due_at::text, status, created_at::text, completed_at::text"


class Store:
    def __init__(self, dsn: str | None = None, owner: str | None = None) -> None:
        self.dsn = (
            dsn
            or os.environ.get("NEXUS_CORE_DATABASE_URL")
            or os.environ.get("NEXUS_DATABASE_URL", "postgresql://nexus:nexus@localhost:5433/nexus")
        )
        self.owner = owner or os.environ.get("NEXUS_CORE_OWNER", "default")
        self._ready = False

    @asynccontextmanager
    async def conn(self) -> AsyncIterator[AsyncConnection[DictRow]]:
        async with await AsyncConnection.connect(
            self.dsn, autocommit=True, row_factory=dict_row
        ) as c:
            if not self._ready:
                await c.execute(SCHEMA_SQL)
                self._ready = True
            yield c

    async def _all(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        async with self.conn() as c:
            cur = await c.execute(sql, params)
            return [dict(r) for r in await cur.fetchall()]

    async def _one(self, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        rows = await self._all(sql, params)
        return rows[0] if rows else None

    # ---- notes ----
    async def note_save(self, title: str, content: str, tags: list[str]) -> dict[str, Any]:
        row = await self._one(
            f"INSERT INTO nexus_core.notes (owner, title, content, tags) VALUES (%s,%s,%s,%s) "
            f"RETURNING {NOTE_COLS}",
            (self.owner, title, content, tags),
        )
        assert row is not None
        return row

    async def note_get(self, note_id: int) -> dict[str, Any] | None:
        return await self._one(
            f"SELECT {NOTE_COLS} FROM nexus_core.notes WHERE owner=%s AND id=%s",
            (self.owner, note_id),
        )

    async def note_delete(self, note_id: int) -> bool:
        row = await self._one(
            "DELETE FROM nexus_core.notes WHERE owner=%s AND id=%s RETURNING id",
            (self.owner, note_id),
        )
        return row is not None

    async def note_search(self, query: str, tag: str | None, limit: int) -> list[dict[str, Any]]:
        tag_sql, tag_params = ("AND %s = ANY(tags)", (tag,)) if tag else ("", ())
        rows = await self._all(
            f"SELECT {NOTE_COLS}, ts_rank(tsv, q) AS score "
            f"FROM nexus_core.notes, websearch_to_tsquery('english', %s) q "
            f"WHERE owner=%s AND tsv @@ q {tag_sql} ORDER BY score DESC LIMIT %s",
            (query, self.owner, *tag_params, limit),
        )
        if rows:
            return rows
        like = f"%{query}%"  # fallback: substring match (handles names/codes FTS misses)
        return await self._all(
            f"SELECT {NOTE_COLS} FROM nexus_core.notes WHERE owner=%s "
            f"AND (title ILIKE %s OR content ILIKE %s) {tag_sql} "
            f"ORDER BY updated_at DESC LIMIT %s",
            (self.owner, like, like, *tag_params, limit),
        )

    async def note_recent(self, limit: int = 10) -> list[dict[str, Any]]:
        return await self._all(
            f"SELECT {NOTE_COLS} FROM nexus_core.notes WHERE owner=%s "
            f"ORDER BY updated_at DESC LIMIT %s",
            (self.owner, limit),
        )

    # ---- tasks ----
    async def task_create(self, title: str, details: str, due_at: str | None) -> dict[str, Any]:
        row = await self._one(
            f"INSERT INTO nexus_core.tasks (owner, title, details, due_at) VALUES (%s,%s,%s,%s) "
            f"RETURNING {TASK_COLS}",
            (self.owner, title, details, due_at),
        )
        assert row is not None
        return row

    async def task_list(self, status: str, limit: int) -> list[dict[str, Any]]:
        where, params = ("", ()) if status == "all" else ("AND status=%s", (status,))
        return await self._all(
            f"SELECT {TASK_COLS} FROM nexus_core.tasks WHERE owner=%s {where} "
            f"ORDER BY status, due_at NULLS LAST, id LIMIT %s",
            (self.owner, *params, limit),
        )

    async def task_complete(self, task_id: int) -> dict[str, Any] | None:
        return await self._one(
            f"UPDATE nexus_core.tasks SET status='done', completed_at=now() "
            f"WHERE owner=%s AND id=%s RETURNING {TASK_COLS}",
            (self.owner, task_id),
        )
