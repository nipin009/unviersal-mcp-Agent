"""Schedules in Postgres (table `schedules`, migration 9)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from nexus.db.pool import Pool
from nexus.schedules.timing import (
    ONCE,
    ScheduleError,
    describe,
    next_run,
    parse_date,
    parse_days,
    parse_time,
    relative_time,
    zone,
)

COLS = (
    "id, user_id, title, prompt, at_time, days, on_date, timezone, enabled, next_run_at, "
    "last_run_at, "
    "last_thread_id, last_status, created_at"
)
MAX_PER_USER = 50


def as_dict(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["when"] = describe(row["at_time"], row["days"], row.get("on_date"))
    return out


async def create(
    pool: Pool,
    user_id: str,
    title: str,
    prompt: str,
    at_time: str,
    days: str,
    timezone: str,
    now: dt.datetime | None = None,
    date: str | None = None,
) -> dict[str, Any]:
    """A repeating schedule (`days`), or a one-time one when `date` is given or `at_time` is
    relative ('in 20 minutes')."""
    title, prompt = " ".join(title.split())[:80], prompt.strip()[:4000]
    if not title or not prompt:
        raise ScheduleError("a schedule needs a title and a task")
    now = now or dt.datetime.now(dt.UTC)
    tz = zone(timezone)
    on_date: dt.date | None = None
    if (moment := relative_time(at_time, now)) is not None:
        local = moment.astimezone(tz)
        at_time, days, on_date = f"{local:%H:%M}", ONCE, local.date()
    elif date is not None and date.strip():
        at_time, days = parse_time(at_time), ONCE
        on_date = parse_date(date, at_time, timezone, now)
    else:
        at_time, days = parse_time(at_time), parse_days(days)
    first = next_run(at_time, days, timezone, now, on_date)
    if first is None:
        raise ScheduleError(
            f"{on_date} at {at_time} ({timezone}) has already passed; pick a later time"
        )
    async with pool.connection() as conn:
        count = await (
            await conn.execute("SELECT count(*) AS n FROM schedules WHERE user_id = %s", (user_id,))
        ).fetchone()
        if count and count["n"] >= MAX_PER_USER:
            raise ScheduleError(f"at most {MAX_PER_USER} schedules per user; delete one first")
        row = await (
            await conn.execute(
                "INSERT INTO schedules (user_id, title, prompt, at_time, days, on_date, "
                f"timezone, next_run_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                f"RETURNING {COLS}",
                (user_id, title, prompt, at_time, days, on_date, timezone, first),
            )
        ).fetchone()
    assert row is not None
    return as_dict(row)


async def list_for(pool: Pool, user_id: str) -> list[dict[str, Any]]:
    async with pool.connection() as conn:
        rows = await (
            await conn.execute(
                f"SELECT {COLS} FROM schedules WHERE user_id = %s ORDER BY created_at",
                (user_id,),
            )
        ).fetchall()
    return [as_dict(r) for r in rows]


async def get(pool: Pool, user_id: str, schedule_id: str) -> dict[str, Any] | None:
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                f"SELECT {COLS} FROM schedules WHERE id = %s AND user_id = %s",
                (schedule_id, user_id),
            )
        ).fetchone()
    return as_dict(row) if row else None


async def find(pool: Pool, user_id: str, ref: str) -> dict[str, Any] | None:
    """By id, or else by title (case-insensitive; the newest match)."""
    try:
        uuid.UUID(ref)
    except ValueError:
        async with pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {COLS} FROM schedules WHERE user_id = %s AND lower(title) = "
                    "lower(%s) ORDER BY created_at DESC LIMIT 1",
                    (user_id, ref.strip()),
                )
            ).fetchone()
        return as_dict(row) if row else None
    return await get(pool, user_id, ref)


async def set_enabled(
    pool: Pool, user_id: str, schedule_id: str, enabled: bool
) -> dict[str, Any] | None:
    current = await get(pool, user_id, schedule_id)
    if current is None:
        return None
    upcoming = (
        next_run(
            current["at_time"],
            current["days"],
            current["timezone"],
            dt.datetime.now(dt.UTC),
            current["on_date"],
        )
        if enabled
        else None
    )
    if enabled and upcoming is None:
        raise ScheduleError("this one-time task's time has passed; create a new one")
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                f"UPDATE schedules SET enabled = %s, next_run_at = %s WHERE id = %s "
                f"AND user_id = %s RETURNING {COLS}",
                (enabled, upcoming, schedule_id, user_id),
            )
        ).fetchone()
    return as_dict(row) if row else None


async def delete(pool: Pool, user_id: str, schedule_id: str) -> bool:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "DELETE FROM schedules WHERE id = %s AND user_id = %s", (schedule_id, user_id)
        )
    return cur.rowcount > 0


async def claim_due(pool: Pool, now: dt.datetime, limit: int = 5) -> list[dict[str, Any]]:
    """Due schedules, each moved on to its next run in the same transaction, so a schedule runs
    once even with several API workers (rows locked by another worker are skipped). A schedule
    missed while the server was down runs once, then continues on its normal times. A
    one-time schedule is switched off once claimed."""
    async with pool.connection() as conn, conn.transaction():
        rows = await (
            await conn.execute(
                f"SELECT {COLS} FROM schedules WHERE enabled AND next_run_at <= %s "
                "ORDER BY next_run_at LIMIT %s FOR UPDATE SKIP LOCKED",
                (now, limit),
            )
        ).fetchall()
        for r in rows:
            upcoming = next_run(r["at_time"], r["days"], r["timezone"], now, r["on_date"])
            await conn.execute(
                "UPDATE schedules SET next_run_at = %s, last_run_at = %s, "
                "last_status = 'running', enabled = %s WHERE id = %s",
                (upcoming, now, upcoming is not None, r["id"]),
            )
    return [as_dict(r) for r in rows]


async def reset_stale(pool: Pool) -> int:
    """At startup: runs still marked running were cut off by the restart."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "UPDATE schedules SET last_status = 'interrupted' WHERE last_status = 'running'"
        )
    return cur.rowcount


async def record(pool: Pool, schedule_id: Any, thread_id: str | None, status: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE schedules SET last_thread_id = COALESCE(%s, last_thread_id), "
            "last_status = %s WHERE id = %s",
            (thread_id, status, schedule_id),
        )
