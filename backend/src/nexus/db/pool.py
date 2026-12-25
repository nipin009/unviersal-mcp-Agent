"""Async Postgres connection pool (psycopg 3), shared by checkpointer, store and app."""

from __future__ import annotations

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

type Pool = AsyncConnectionPool[AsyncConnection[DictRow]]


def create_pool(database_url: str, *, min_size: int = 1, max_size: int = 10) -> Pool:
    return AsyncConnectionPool(
        conninfo=database_url,
        connection_class=AsyncConnection[DictRow],
        min_size=min_size,
        max_size=max_size,
        open=False,
        # Hosted databases close idle connections: test one before handing it out.
        check=AsyncConnectionPool.check_connection,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
    )


async def check_database(pool: Pool) -> dict[str, object]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT version() AS version, "
            "EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') AS pgvector"
        )
        row = await cur.fetchone()
    if row is None:
        return {"ok": False, "error": "empty result"}
    return {"ok": True, "pgvector": bool(row["pgvector"]), "version": str(row["version"])[:40]}
