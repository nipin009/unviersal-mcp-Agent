"""Eval runs in the database: started from the admin page or the CLI, one at a time.

The run itself is a separate process (`nexus eval`), so a server reload doesn't end it. It
reports progress here and reads the stop request from here; a run that stops reporting is
marked interrupted."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any

from psycopg.errors import UniqueViolation

from nexus.db.pool import Pool
from nexus.observability.logging import get_logger

log = get_logger(__name__)

HEARTBEAT_S = 3.0
STALE = "90 seconds"


class EvalBusyError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("an eval run is already in progress")


class EvalStore:
    def __init__(self, pool: Pool) -> None:
        self.pool = pool

    async def start(
        self, *, model: str, source: str, tasks: list[str], repeat: int, full: bool
    ) -> str:
        await self.close_stale()
        try:
            async with self.pool.connection() as conn:
                row = await (
                    await conn.execute(
                        "INSERT INTO eval_runs (model, source, tasks, repeat, is_full) "
                        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                        (model, source, tasks, repeat, full),
                    )
                ).fetchone()
        except UniqueViolation as exc:
            raise EvalBusyError from exc
        assert row is not None
        return str(row["id"])

    async def close_stale(self) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE eval_runs SET status = 'interrupted', ended_at = heartbeat_at, "
                "phase = NULL, error = 'the eval process stopped without finishing' "
                "WHERE status = 'running' AND heartbeat_at < now() - %s::interval",
                (STALE,),
            )

    async def beat(self, run_id: str) -> bool:
        """Report that the run is alive; True when it should stop."""
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "UPDATE eval_runs SET heartbeat_at = now() WHERE id = %s "
                    "RETURNING stop_requested OR status <> 'running' AS stop",
                    (run_id,),
                )
            ).fetchone()
        return row is None or bool(row["stop"])

    async def setup(self, run_id: str, setup: dict[str, Any]) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE eval_runs SET setup = %s WHERE id = %s", (_json(setup), run_id)
            )

    async def full_run_before(self, run_id: str) -> dict[str, Any] | None:
        """The last full run completed before this one started, to compare with."""
        async with self.pool.connection() as conn:
            return await (
                await conn.execute(
                    "SELECT p.id, p.started_at FROM eval_runs p, eval_runs r WHERE r.id = %s "
                    "AND p.is_full AND p.status = 'completed' AND p.started_at < r.started_at "
                    "ORDER BY p.started_at DESC LIMIT 1",
                    (run_id,),
                )
            ).fetchone()

    async def phase(self, run_id: str, text: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE eval_runs SET phase = %s WHERE id = %s", (text, run_id))

    async def add(self, run_id: str, r: dict[str, Any]) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO eval_results (run_id, task, attempt, request, passed, failures, "
                "scores, seconds, steps, tool_calls, tool_errors, answer, trace, timing) VALUES "
                "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    run_id,
                    r["task"],
                    r["run"],
                    r["request"],
                    r["passed"],
                    _json(r["failures"]),
                    _json(r["scores"]),
                    r["seconds"],
                    r["steps"],
                    r["tool_calls"],
                    r["tool_errors"],
                    _text(r["answer"]),
                    _json(r["trace"]),
                    _json(r["timing"]),
                ),
            )

    async def judged(self, run_id: str, r: dict[str, Any]) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE eval_results SET scores = %s, reasons = %s "
                "WHERE run_id = %s AND task = %s AND attempt = %s",
                (_json(r["scores"]), _json(r["reasons"]), run_id, r["task"], r["run"]),
            )

    async def finish(
        self,
        run_id: str,
        status: str,
        summary: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE eval_runs SET status = %s, ended_at = now(), phase = NULL, summary = %s, "
                "error = %s WHERE id = %s AND status = 'running'",
                (status, _json(summary) if summary else None, error, run_id),
            )

    async def request_stop(self, run_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE eval_runs SET stop_requested = true WHERE id = %s AND status = 'running'",
                (run_id,),
            )
        return cur.rowcount == 1

    async def runs(self, limit: int = 30) -> list[dict[str, Any]]:
        await self.close_stale()
        async with self.pool.connection() as conn:
            return await (
                await conn.execute(
                    "SELECT r.id, r.status, r.source, r.model, r.is_full, r.repeat, r.started_at, "
                    "r.ended_at, r.phase, r.stop_requested, r.error, r.summary, r.setup, "
                    "cardinality(r.tasks) * r.repeat AS planned, "
                    "(SELECT count(*) FROM eval_results e WHERE e.run_id = r.id) AS done "
                    "FROM eval_runs r ORDER BY r.started_at DESC LIMIT %s",
                    (limit,),
                )
            ).fetchall()

    async def trend(self, days: int = 30) -> list[dict[str, Any]]:
        """The scores of every full run of the last days, oldest first."""
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT id, started_at, summary FROM eval_runs WHERE is_full "
                    "AND status = 'completed' AND started_at >= now() - make_interval(days => %s) "
                    "ORDER BY started_at",
                    (days,),
                )
            ).fetchall()
        return [
            {
                "id": str(r["id"]),
                "started_at": r["started_at"].isoformat(),
                "overall": r["summary"]["overall"],
                "scores": {m["key"]: m["score"] for m in r["summary"]["metrics"]},
                "passed": r["summary"]["passed"],
                "total": r["summary"]["total"],
            }
            for r in rows
        ]

    async def results(self, run_id: str) -> list[dict[str, Any]]:
        async with self.pool.connection() as conn:
            return await (
                await conn.execute(
                    "SELECT task, attempt, request, passed, failures, scores, reasons, timing, "
                    "seconds, steps, tool_calls, tool_errors, answer, trace "
                    "FROM eval_results WHERE run_id = %s ORDER BY id",
                    (run_id,),
                )
            ).fetchall()

    @contextlib.asynccontextmanager
    async def watching(self, run_id: str) -> Any:
        """While inside: report the run alive, and cancel the current task on a stop request."""
        me = asyncio.current_task()
        assert me is not None

        async def watch() -> None:
            while True:
                try:
                    if await self.beat(run_id):
                        me.cancel()
                        return
                except Exception as exc:  # the database restarting must not end the run
                    log.warning("eval_heartbeat_failed", error=str(exc))
                await asyncio.sleep(HEARTBEAT_S)

        task = asyncio.create_task(watch(), name="eval-heartbeat")
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def _text(value: str) -> str:
    return value.replace("\x00", "")  # Postgres text can't hold NUL


def _json(value: Any) -> str:
    return json.dumps(value, default=str).replace("\\u0000", "")
