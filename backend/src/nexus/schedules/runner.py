"""Runs due schedules: each run is a new conversation, started through the run manager like a
message the user sent (same tools, approvals, audit and activity records). A step that needs
approval waits in that conversation until the user answers it."""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

from nexus.agent.runs import RunManager
from nexus.db.pool import Pool
from nexus.db.threads import create_thread, set_unread
from nexus.db.usage import DailyLimitError, DailyUsage
from nexus.observability.logging import get_logger
from nexus.schedules import store
from nexus.schedules.timing import zone

log = get_logger(__name__)


def scheduled_request(s: dict[str, Any], now: dt.datetime) -> str:
    local = now.astimezone(zone(s["timezone"]))
    return (
        f"{s['prompt'].strip()}\n\n"
        f'(Scheduled task "{s["title"]}", started automatically on '
        f"{local:%A %d %B %Y at %H:%M}. Do the task now and give the result; the user is not "
        "here to answer questions.)"
    )


class Scheduler:
    def __init__(
        self,
        pool: Pool,
        runs: RunManager,
        new_turn: Callable[[str], dict[str, Any]],
        interval_s: float = 30.0,
        usage: DailyUsage | None = None,
    ) -> None:
        self.pool = pool
        self.runs = runs
        self.new_turn = new_turn
        self.interval_s = interval_s
        self.usage = usage
        self._tasks: set[asyncio.Task[None]] = set()

    async def run_forever(self) -> None:
        try:
            stale = await store.reset_stale(self.pool)
            if stale:
                log.warning("schedule_runs_interrupted", count=stale)
        except Exception as exc:
            log.warning("schedule_reset_failed", error=f"{type(exc).__name__}: {exc}"[:300])
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # a database hiccup must not stop the scheduler
                log.warning("scheduler_tick_failed", error=f"{type(exc).__name__}: {exc}"[:300])
            await asyncio.sleep(self.interval_s)

    async def tick(self, now: dt.datetime | None = None) -> int:
        now = now or dt.datetime.now(dt.UTC)
        due = await store.claim_due(self.pool, now)
        for s in due:
            # Each is already moved on to its next run: one failing must not skip the others.
            try:
                await self.start(s, now)
            except DailyLimitError:
                log.info("schedule_over_daily_limit", schedule=str(s["id"]))
                await store.record(self.pool, s["id"], None, "daily_limit")
            except Exception as exc:
                log.warning(
                    "schedule_start_failed",
                    schedule=str(s["id"]),
                    error=f"{type(exc).__name__}: {exc}"[:300],
                )
                await store.record(self.pool, s["id"], None, "error")
        return len(due)

    async def start(self, s: dict[str, Any], now: dt.datetime | None = None) -> str:
        """Run schedule `s` now in a new conversation; returns its thread id. Counts as one of
        a non-admin's questions of the day (DailyLimitError when none is left)."""
        if self.usage is not None and not await self.usage.is_admin(str(s["user_id"])):
            await self.usage.take(str(s["user_id"]))
        now = now or dt.datetime.now(dt.UTC)
        local = now.astimezone(zone(s["timezone"]))
        thread = await create_thread(
            self.pool, uuid.UUID(str(s["user_id"])), title=f"{s['title']} · {local:%d %b %H:%M}"
        )
        tid, uid = str(thread["id"]), str(s["user_id"])
        await store.record(self.pool, s["id"], tid, "running")
        # No prompt prewarm afterwards: nobody is waiting to reply here, and it would push the
        # conversation the user is in out of Ollama's prompt cache.
        stream = self.runs.start(
            tid, uid, self.new_turn(scheduled_request(s, now)), after_turn=False
        )
        task = asyncio.create_task(self._follow(s, tid, stream), name=f"schedule:{s['id']}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        log.info("schedule_started", schedule=str(s["id"]), thread_id=tid)
        return tid

    async def _follow(self, s: dict[str, Any], tid: str, stream: Any) -> None:
        status = "error"
        try:
            async for event in stream:
                if event.get("type") == "done":
                    status = str(event.get("status", "error"))
        finally:
            await store.record(self.pool, s["id"], tid, status)
            try:  # the result (or a question awaiting approval) waits for the user
                await set_unread(self.pool, tid, True)
            except Exception:
                log.exception("schedule_mark_unread_failed", thread_id=tid)
            log.info("schedule_finished", schedule=str(s["id"]), thread_id=tid, status=status)

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
