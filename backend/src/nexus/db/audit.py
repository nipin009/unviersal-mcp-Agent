"""Audit trail of every tool call the agent makes."""

from __future__ import annotations

from typing import Any, TypedDict

from psycopg.types.json import Jsonb

from nexus.db.pool import Pool
from nexus.observability.logging import get_logger
from nexus.security.redact import redact

log = get_logger(__name__)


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


class PostgresAuditSink:
    def __init__(self, pool: Pool) -> None:
        self.pool = pool

    async def __call__(self, record: AuditRecord) -> None:
        try:
            async with self.pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO audit_log (user_id, thread_id, tool_call_id, server, tool, risk, "
                    "decision, status, duration_ms, args, error, run_id) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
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
                    ),
                )
        except Exception as exc:  # auditing must never break the agent run
            log.error("audit_write_failed", error=str(exc), tool=record.get("tool"))
