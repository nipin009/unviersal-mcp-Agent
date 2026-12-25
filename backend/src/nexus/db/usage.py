"""What non-admin users may use per day (questions, uploads, voice), and who made which file.

Counted in a table of its own, in one statement: counting the `runs` rows first and starting
after let several messages sent at the same moment all pass the last free place."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Literal
from zoneinfo import ZoneInfo

from nexus.config import Settings
from nexus.db.pool import Pool

Kind = Literal["question", "upload", "voice"]


class DailyLimitError(Exception):
    """The message is safe to show the user."""


@dataclass(frozen=True)
class DailyUsage:
    """The users' allowance; a new day starts at midnight in the agent's time zone."""

    pool: Pool
    settings: Settings

    def today(self) -> dt.date:
        return dt.datetime.now(ZoneInfo(self.settings.agent_timezone)).date()

    def limit(self, kind: Kind) -> int:
        s = self.settings
        return {
            "question": s.user_daily_messages,
            "upload": s.user_daily_uploads,
            "voice": s.user_daily_voice,
        }[kind]

    async def is_admin(self, user_id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT is_admin FROM users WHERE id = %s", (user_id,))
            row = await cur.fetchone()
        return bool(row and row["is_admin"])

    async def used(self, user_id: str, kind: Kind = "question") -> int:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT used FROM daily_usage WHERE user_id = %s AND day = %s AND kind = %s",
                (user_id, self.today(), kind),
            )
            row = await cur.fetchone()
        return int(row["used"]) if row else 0

    async def take(self, user_id: str, kind: Kind = "question") -> None:
        """Use one of today's places; DailyLimitError when none is left. The caller has made
        sure the user is not an admin."""
        limit = self.limit(kind)
        if limit <= 0:
            return
        day, total = self.today(), self.settings.guests_daily_messages
        async with self.pool.connection() as conn, conn.transaction():
            if kind == "question" and total > 0:
                # One at a time, so that the sum can't be passed by simultaneous messages.
                await conn.execute("SELECT pg_advisory_xact_lock(727275)")
                cur = await conn.execute(
                    "SELECT coalesce(sum(used), 0) AS n FROM daily_usage "
                    "WHERE day = %s AND kind = 'question'",
                    (day,),
                )
                row = await cur.fetchone()
                if row and row["n"] >= total:
                    raise DailyLimitError(
                        "Hugo has answered all the questions it can today. Please come back "
                        "tomorrow."
                    )
            cur = await conn.execute(
                "INSERT INTO daily_usage AS d (user_id, day, kind, used) VALUES (%s, %s, %s, 1) "
                "ON CONFLICT (user_id, day, kind) DO UPDATE SET used = d.used + 1 "
                "WHERE d.used < %s RETURNING used",
                (user_id, day, kind, limit),
            )
            if await cur.fetchone() is None:
                what = {
                    "question": f"all {limit} questions",
                    "upload": f"all {limit} file uploads",
                    "voice": f"all {limit} voice messages",
                }[kind]
                raise DailyLimitError(f"You have used {what} for today. Please come back tomorrow.")

    async def give_back(self, user_id: str, kind: Kind = "question") -> None:
        """Nothing was started after all (the conversation was busy, the file was refused)."""
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE daily_usage SET used = greatest(used - 1, 0) "
                "WHERE user_id = %s AND day = %s AND kind = %s",
                (user_id, self.today(), kind),
            )


class FileOwners:
    """Who a file under workspace/reports was made for: the folder is shared by all users."""

    def __init__(self, pool: Pool) -> None:
        self.pool = pool

    async def add(self, user_id: str | None, paths: list[str]) -> None:
        if user_id is None or not paths:
            return
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO report_files (path, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(p, user_id) for p in paths],
            )

    async def may_open(self, user_id: str, path: str, *, admin: bool) -> bool:
        """The user's own files; files from before this was recorded are the admin's."""
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT count(*) AS n, count(*) FILTER (WHERE user_id = %s) AS own "
                "FROM report_files WHERE path = %s",
                (user_id, path),
            )
            row = await cur.fetchone()
        assert row is not None
        return bool(row["own"]) or (admin and not row["n"])
