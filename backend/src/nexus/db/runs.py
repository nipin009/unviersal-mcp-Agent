"""Persistence of agent runs (one row per run) for the activity dashboard."""

from __future__ import annotations

from typing import Any

from nexus.db.pool import Pool
from nexus.observability.logging import get_logger

log = get_logger(__name__)


class PostgresRunStore:
    def __init__(self, pool: Pool) -> None:
        self.pool = pool

    async def start(
        self, run_id: str, thread_id: str, user_id: str | None, kind: str, input: str | None = None
    ) -> None:
        try:
            async with self.pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO runs (id, thread_id, user_id, kind, status, input) "
                    "VALUES (%s, %s, %s, %s, 'running', %s)",
                    (run_id, thread_id, user_id, kind, input),
                )
        except Exception as exc:  # metrics must never break a run
            log.warning("run_record_failed", error=str(exc)[:200])

    async def finish(self, run_id: str, status: str, metrics: dict[str, Any]) -> None:
        try:
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE runs SET status = %s, ended_at = now(), "
                    "duration_ms = (extract(epoch FROM now() - started_at) * 1000)::int, "
                    "model = %s, llm_calls = %s, llm_ms = %s, input_tokens = %s, "
                    "output_tokens = %s, tool_calls = %s, tool_errors = %s, error = %s, "
                    "trace_id = %s, output = %s, load_ms = %s, prompt_ms = %s, gen_ms = %s "
                    "WHERE id = %s",
                    (
                        status,
                        metrics.get("model"),
                        metrics.get("llm_calls", 0),
                        metrics.get("llm_ms", 0),
                        metrics.get("input_tokens", 0),
                        metrics.get("output_tokens", 0),
                        metrics.get("tool_calls", 0),
                        metrics.get("tool_errors", 0),
                        (metrics.get("error") or "")[:2000] or None,
                        metrics.get("trace_id"),
                        metrics.get("output"),
                        metrics.get("load_ms", 0),
                        metrics.get("prompt_ms", 0),
                        metrics.get("gen_ms", 0),
                        run_id,
                    ),
                )
        except Exception as exc:
            log.warning("run_record_failed", error=str(exc)[:200])

    async def close_stale(self) -> None:
        """Runs left 'running' by a crash/restart are marked as interrupted."""
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE runs SET status = 'cancelled', ended_at = now(), "
                "error = 'server restarted' WHERE status = 'running'"
            )
