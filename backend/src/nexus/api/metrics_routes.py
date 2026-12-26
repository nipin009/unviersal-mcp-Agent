"""Activity dashboard data: runs, LLM/tool time, tool reliability per server, approvals,
recent failures. Admins see everyone (or `?mine=true`); other users only their own activity.
All queries use a single optional user filter: `(%(uid)s IS NULL OR user_id = %(uid)s)`."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query, Request

from nexus.api.deps import pool, runtime
from nexus.security.auth import CurrentUser

router = APIRouter(prefix="/metrics", tags=["metrics"])

TOTALS = """
SELECT count(*)                                              AS runs,
       count(*) FILTER (WHERE status = 'completed')           AS completed,
       count(*) FILTER (WHERE status = 'error')               AS errors,
       count(*) FILTER (WHERE status = 'cancelled')           AS cancelled,
       count(*) FILTER (WHERE status = 'awaiting_approval')   AS awaiting_approval,
       count(*) FILTER (WHERE status = 'running')             AS running,
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms,
       coalesce(sum(llm_calls), 0)     AS llm_calls,
       coalesce(sum(llm_ms), 0)        AS llm_ms,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms)
           FILTER (WHERE kind = 'message' AND status = 'completed') AS answer_p50_ms,
       coalesce(sum(input_tokens), 0)  AS input_tokens,
       coalesce(sum(output_tokens), 0) AS output_tokens,
       coalesce(sum(tool_calls), 0)    AS tool_calls,
       coalesce(sum(tool_errors), 0)   AS tool_errors
FROM runs WHERE started_at >= %(since)s AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid)
"""

TIMELINE = """
WITH buckets AS (
    SELECT generate_series(date_trunc(%(bucket)s, %(since)s::timestamptz),
                           date_trunc(%(bucket)s, now()), %(step)s::interval) AS t
)
SELECT b.t,
       count(r.id)                                       AS runs,
       count(r.id) FILTER (WHERE r.status = 'error')     AS errors,
       coalesce(sum(r.tool_calls), 0)                    AS tool_calls,
       coalesce(sum(r.tool_errors), 0)                   AS tool_errors,
       coalesce(sum(r.llm_ms), 0)                        AS llm_ms,
       coalesce(sum(r.input_tokens), 0)                  AS input_tokens,
       coalesce(sum(r.output_tokens), 0)                 AS output_tokens,
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY r.duration_ms)
           FILTER (WHERE r.kind = 'message' AND r.status = 'completed') AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY r.duration_ms)
           FILTER (WHERE r.kind = 'message' AND r.status = 'completed') AS p95_ms
FROM buckets b
LEFT JOIN runs r ON date_trunc(%(bucket)s, r.started_at) = b.t
     AND r.started_at >= %(since)s AND (%(uid)s::uuid IS NULL OR r.user_id = %(uid)s::uuid)
GROUP BY b.t ORDER BY b.t
"""

SERVERS = """
SELECT coalesce(server, '(unknown)') AS server,
       count(*) FILTER (WHERE status <> 'skipped')           AS calls,
       count(*) FILTER (WHERE status = 'error')              AS errors,
       count(*) FILTER (WHERE status = 'skipped')            AS skipped,
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms,
       coalesce(sum(duration_ms), 0)                         AS total_ms
FROM audit_log WHERE at >= %(since)s AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid)
GROUP BY 1 ORDER BY calls DESC
"""

TOOLS = """
SELECT tool, server,
       count(*) FILTER (WHERE status <> 'skipped') AS calls,
       count(*) FILTER (WHERE status = 'error')    AS errors,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms
FROM audit_log WHERE at >= %(since)s AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid)
GROUP BY 1, 2 ORDER BY calls DESC, errors DESC LIMIT 12
"""

# Only runs whose model provider reported the split (Ollama), so older runs and other
# providers don't show up as unexplained time.
BREAKDOWN = """
WITH r AS (
    SELECT id, llm_ms, load_ms, prompt_ms, gen_ms, input_tokens, llm_calls FROM runs
    WHERE started_at >= %(since)s AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid)
      AND prompt_ms + gen_ms > 0
)
SELECT count(*)                          AS runs,
       coalesce(sum(llm_ms), 0)          AS llm_ms,
       coalesce(sum(load_ms), 0)         AS load_ms,
       coalesce(sum(prompt_ms), 0)       AS prompt_ms,
       coalesce(sum(gen_ms), 0)          AS gen_ms,
       coalesce(sum(input_tokens), 0)    AS input_tokens,
       coalesce(sum(llm_calls), 0)       AS llm_calls,
       (SELECT coalesce(sum(a.duration_ms), 0) FROM audit_log a
         WHERE a.run_id IN (SELECT id FROM r)) AS tool_ms
FROM r
"""

MODELS = """
SELECT coalesce(model, '(none)')                          AS model,
       count(*)                                           AS runs,
       count(*) FILTER (WHERE status = 'error')           AS errors,
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY duration_ms)
           FILTER (WHERE kind = 'message' AND status = 'completed') AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms)
           FILTER (WHERE kind = 'message' AND status = 'completed') AS p95_ms,
       coalesce(sum(llm_calls), 0)                        AS llm_calls,
       coalesce(sum(input_tokens), 0)                     AS input_tokens,
       coalesce(sum(output_tokens), 0)                    AS output_tokens,
       -- only runs that report writing time (Ollama)
       sum(output_tokens) FILTER (WHERE gen_ms > 0) * 1000.0
           / nullif(sum(gen_ms), 0)                       AS tokens_per_s
FROM runs WHERE started_at >= %(since)s AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid)
  AND llm_calls > 0
GROUP BY 1 ORDER BY runs DESC LIMIT 10
"""

DECISIONS = """
SELECT decision, count(*) AS n FROM audit_log
WHERE at >= %(since)s AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid) GROUP BY 1
"""

# An admin sees other users' questions, answers and tool results. With NEXUS_ADMIN_SEES_PRIVATE
# off (`hide`), not what comes from a user's own data: a call that read some (mail, files,
# uploads) is `private`, and so is every answer from then on in that conversation, since it may
# repeat it. Searching must not reach the hidden answers either, or it would give them away.
PRIVATE_RUN = """(%(hide)s AND r.user_id IS DISTINCT FROM %(viewer)s::uuid AND EXISTS (
    SELECT 1 FROM audit_log p WHERE p.thread_id = r.thread_id AND p.private
       AND p.at <= coalesce(r.ended_at, now())))"""

FAILURES = f"""
(SELECT started_at AS at, 'run' AS kind, thread_id, NULL AS tool, NULL AS server,
        CASE WHEN {PRIVATE_RUN} THEN '(hidden: private data)' ELSE error END AS error,
        id AS run_id
   FROM runs r WHERE status = 'error' AND started_at >= %(since)s
     AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid))
UNION ALL
(SELECT at, 'tool' AS kind, thread_id, tool, server,
        CASE WHEN %(hide)s AND private AND user_id IS DISTINCT FROM %(viewer)s::uuid
             THEN '(hidden: private data)' ELSE error END AS error, run_id
   FROM audit_log WHERE status = 'error' AND at >= %(since)s
     AND (%(uid)s::uuid IS NULL OR user_id = %(uid)s::uuid))
ORDER BY at DESC LIMIT 15
"""


def _num(v: Any) -> float | int | None:
    if v is None:
        return None
    return round(float(v)) if not isinstance(v, int) else v


@router.get("/overview")
async def overview(
    user: CurrentUser,
    request: Request,
    days: int = Query(7, ge=1, le=90),
    mine: bool = False,
) -> dict[str, Any]:
    uid = None if (user.is_admin and not mine) else str(user.id)
    since = datetime.now(UTC) - timedelta(days=days)
    hourly = days <= 2
    params = {
        "since": since,
        "uid": uid,
        "viewer": str(user.id),
        "hide": not request.app.state.settings.admin_sees_private,
        "bucket": "hour" if hourly else "day",
        "step": "1 hour" if hourly else "1 day",
    }
    async with pool(request).connection() as conn:
        totals = await (await conn.execute(TOTALS, params)).fetchone() or {}
        timeline = await (await conn.execute(TIMELINE, params)).fetchall()
        servers = await (await conn.execute(SERVERS, params)).fetchall()
        tools = await (await conn.execute(TOOLS, params)).fetchall()
        models = await (await conn.execute(MODELS, params)).fetchall()
        decisions = await (await conn.execute(DECISIONS, params)).fetchall()
        breakdown = await (await conn.execute(BREAKDOWN, params)).fetchone() or {}
        failures = await (await conn.execute(FAILURES, params)).fetchall()

    finished = (totals.get("completed") or 0) + (totals.get("errors") or 0)
    tool_ms = sum(int(s["total_ms"] or 0) for s in servers)
    live = (
        {s["name"]: s for s in runtime(request).hub.status(str(user.id))}
        if request.app.state.runtime
        else {}
    )
    return {
        "scope": "all" if uid is None else "mine",
        "range": {"days": days, "since": since.isoformat(), "bucket": params["bucket"]},
        "totals": {
            **{k: _num(v) for k, v in totals.items()},
            "success_rate": (totals.get("completed") or 0) / finished if finished else None,
            "tool_ms": tool_ms,
        },
        "timeline": [
            {
                "t": r["t"].isoformat(),
                "runs": r["runs"],
                "errors": r["errors"],
                "tool_calls": int(r["tool_calls"]),
                "tool_errors": int(r["tool_errors"]),
                "llm_ms": int(r["llm_ms"]),
                "input_tokens": int(r["input_tokens"]),
                "output_tokens": int(r["output_tokens"]),
                "p50_ms": _num(r["p50_ms"]),
                "p95_ms": _num(r["p95_ms"]),
            }
            for r in timeline
        ],
        "models": [{k: _num(v) if k != "model" else v for k, v in m.items()} for m in models],
        "servers": [
            {
                **{k: _num(v) if k != "server" else v for k, v in s.items()},
                "state": live.get(s["server"], {}).get("state"),
            }
            for s in servers
        ],
        "tools": [
            {k: _num(v) if k not in ("tool", "server") else v for k, v in t.items()} for t in tools
        ],
        "approvals": {d["decision"]: d["n"] for d in decisions},
        "time_breakdown": {k: int(v or 0) for k, v in breakdown.items()},
        "failures": [
            {
                "at": f["at"].isoformat(),
                "kind": f["kind"],
                "thread_id": str(f["thread_id"]) if f["thread_id"] else None,
                "run_id": str(f["run_id"]) if f["run_id"] else None,
                "tool": f["tool"],
                "server": f["server"],
                "error": (f["error"] or "")[:300],
            }
            for f in failures
        ],
        "health": [
            {
                "name": s["name"],
                "state": s["state"],
                "tools": s.get("tools"),
                "error": s.get("error"),
            }
            for s in live.values()
        ],
    }


CONV_THREADS = f"""
SELECT t.id, t.title, t.user_id, u.email,
       max(r.started_at)                              AS last_at,
       count(r.id)                                    AS runs,
       coalesce(sum(r.tool_calls), 0)                 AS tool_calls,
       count(r.id) FILTER (WHERE r.status = 'error')  AS errors
FROM runs r
JOIN threads t ON t.id = r.thread_id
JOIN users u ON u.id = t.user_id
WHERE r.started_at >= %(since)s
  AND (%(uid)s::uuid IS NULL OR r.user_id = %(uid)s::uuid)
  AND (%(q)s::text IS NULL OR t.title ILIKE %(q)s OR r.input ILIKE %(q)s
       OR (r.output ILIKE %(q)s AND NOT {PRIVATE_RUN}))
GROUP BY t.id, t.title, t.user_id, u.email
ORDER BY last_at DESC
LIMIT %(limit)s
"""

CONV_RUNS = f"""
SELECT id, thread_id, kind, status, started_at, duration_ms, input, output, llm_calls, error, model,
       llm_ms, load_ms, prompt_ms, gen_ms, input_tokens, {PRIVATE_RUN} AS hidden
FROM runs r WHERE thread_id = ANY(%(threads)s::uuid[]) AND started_at >= %(since)s
ORDER BY started_at
"""

CONV_TOOLS = """
SELECT run_id, tool, server, risk, decision, status, duration_ms, error, args, result, private,
       (%(hide)s AND private AND user_id IS DISTINCT FROM %(viewer)s::uuid) AS hidden
FROM audit_log WHERE run_id = ANY(%(runs)s::uuid[]) ORDER BY at, id
"""


@router.get("/conversations")
async def conversations(
    user: CurrentUser,
    request: Request,
    days: int = Query(7, ge=1, le=90),
    mine: bool = False,
    q: str | None = Query(None, max_length=200),
    limit: int = Query(30, ge=1, le=100),
) -> dict[str, Any]:
    """Recent conversations with each turn's request, the tools called (in order, with
    decision, status, duration, redacted arguments and result) and the answer. An admin sees
    every user's; what comes from their own data depends on a setting (see PRIVATE_RUN)."""
    who = {"viewer": str(user.id), "hide": not request.app.state.settings.admin_sees_private}
    uid = None if (user.is_admin and not mine) else str(user.id)
    since = datetime.now(UTC) - timedelta(days=days)
    pattern = f"%{q.strip()}%" if q and q.strip() else None
    async with pool(request).connection() as conn:
        threads = await (
            await conn.execute(
                CONV_THREADS,
                {"since": since, "uid": uid, "q": pattern, "limit": limit, **who},
            )
        ).fetchall()
        tids = [t["id"] for t in threads]
        runs = (
            await (
                await conn.execute(CONV_RUNS, {"threads": tids, "since": since, **who})
            ).fetchall()
            if tids
            else []
        )
        rids = [r["id"] for r in runs]
        tools = (
            await (await conn.execute(CONV_TOOLS, {"runs": rids, **who})).fetchall() if rids else []
        )

    by_run: dict[Any, list[dict[str, Any]]] = {}
    for c in tools:
        by_run.setdefault(c["run_id"], []).append(
            {
                "tool": c["tool"],
                "server": c["server"],
                "risk": c["risk"],
                "decision": c["decision"],
                "status": c["status"],
                "duration_ms": c["duration_ms"],
                "error": None if c["hidden"] else (c["error"] or "")[:300] or None,
                "args": json.dumps(c["args"], ensure_ascii=False, default=str)[:300]
                if c["args"] and not c["hidden"]
                else None,
                "result": None if c["hidden"] else c["result"],
                "private": c["private"],
            }
        )
    by_thread: dict[Any, list[dict[str, Any]]] = {}
    for r in runs:
        by_thread.setdefault(r["thread_id"], []).append(
            {
                "run_id": str(r["id"]),
                "kind": r["kind"],
                "status": r["status"],
                "started_at": r["started_at"].isoformat(),
                "duration_ms": r["duration_ms"],
                "input": r["input"],
                "output": None if r["hidden"] else r["output"],
                "hidden": r["hidden"],
                "llm_calls": r["llm_calls"],
                "model": r["model"],
                "llm_ms": r["llm_ms"],
                "load_ms": r["load_ms"],
                "prompt_ms": r["prompt_ms"],
                "gen_ms": r["gen_ms"],
                "input_tokens": r["input_tokens"],
                "error": None if r["hidden"] else (r["error"] or "")[:300] or None,
                "tools": by_run.get(r["id"], []),
            }
        )
    return {
        "scope": "all" if uid is None else "mine",
        "conversations": [
            {
                "thread_id": str(t["id"]),
                "title": t["title"],
                "user_email": t["email"],
                "own": str(t["user_id"]) == str(user.id),
                "last_at": t["last_at"].isoformat(),
                "runs": t["runs"],
                "tool_calls": int(t["tool_calls"]),
                "errors": t["errors"],
                "turns": by_thread.get(t["id"], []),
            }
            for t in threads
        ],
    }
