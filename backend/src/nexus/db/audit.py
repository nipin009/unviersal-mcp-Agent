"""Audit trail of every tool call the agent makes."""

from __future__ import annotations

from typing import Any, TypedDict

from psycopg.types.json import Jsonb

from nexus.db.pool import Pool
from nexus.observability.logging import get_logger
from nexus.security.redact import redact

log = get_logger(__name__)

MAX_RESULT = 2000  # characters of a tool result kept for the activity page


class AuditRecord(TypedDict, total=False):
    user_id: str | None
    thread_id: str | None
    tool_call_id: str
    server: str | None
    tool: str
    risk: str | None
    decision: str
    status: str
    duration_ms: int | None
    args: dict[str, Any]
    error: str | None
    run_id: str | None
    private: bool  # the call read the user's own data
    result: str | None  # what the tool returned; when private, stored only if admins may see it


class PostgresAuditSink:
    def __init__(self, pool: Pool, *, keep_private: bool = False) -> None:
        self.pool = pool
        self.keep_private = keep_private  # NEXUS_ADMIN_SEES_PRIVATE

    async def __call__(self, record: AuditRecord) -> None:
        # Unknown counts as private: a caller that forgot to say must not expose anything.
        private = record.get("private", True)
        keep = self.keep_private or not private
        try:
            async with self.pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO audit_log (user_id, thread_id, tool_call_id, server, tool, risk, "
                    "decision, status, duration_ms, args, error, run_id, private, result) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        record.get("user_id"),
                        record.get("thread_id"),
                        record.get("tool_call_id"),
                        record.get("server"),
                        record["tool"],
                        record.get("risk"),
                        record["decision"],
                        record["status"],
                        record.get("duration_ms"),
                        Jsonb(redact(record.get("args") or {})),
                        (record.get("error") or "")[:2000] or None,
                        record.get("run_id"),
                        private,
                        redact(record.get("result"), max_str=MAX_RESULT) if keep else None,
                    ),
                )
        except Exception as exc:  # auditing must never break the agent run
            log.error("audit_write_failed", error=str(exc), tool=record.get("tool"))
