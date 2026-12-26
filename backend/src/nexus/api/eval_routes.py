"""The admin page's evals: scores and history, and starting or stopping a run.

A run is a `nexus eval` process on the local Ollama qwen3:8b; it saves its progress in the
database (see nexus.eval_store), which these routes read."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from nexus.api.deps import pool
from nexus.config import REPO_ROOT, Settings
from nexus.eval_score import CATEGORIES, EVAL_MODEL, METRICS, REQUIRED_OVERALL, category, summarize
from nexus.eval_store import EvalBusyError, EvalStore
from nexus.evals import EVAL_PDF, TASKS
from nexus.security.auth import AdminUser

router = APIRouter(prefix="/evals", tags=["evals"])


class StartEval(BaseModel):
    category: str | None = None  # None = every task
    repeat: int = Field(1, ge=1, le=3)


async def _blocker(request: Request) -> str | None:
    """Why evals can't run on this server, if they can't."""
    settings: Settings = request.app.state.settings
    if not EVAL_PDF.exists():
        return "Evals need the project's test files: run them where Hugo is developed."
    async with pool(request).connection() as conn:
        row = await (
            await conn.execute("SELECT to_regclass('demo.products') IS NOT NULL AS ok")
        ).fetchone()
    if row is None or not row["ok"]:
        return "Evals need the demo store data: run `make seed`."
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            tags = (await client.get(f"{settings.ollama_base_url}/api/tags")).json()
        names = {m["name"] for m in tags["models"]}
    except (httpx.HTTPError, KeyError, ValueError):
        return "Ollama isn't running. Start it, then refresh."
    if EVAL_MODEL not in names:
        return f"Ollama doesn't have {EVAL_MODEL}: run `ollama pull {EVAL_MODEL}`."
    return None


def _run(r: dict[str, Any]) -> dict[str, Any]:
    return {
        **r,
        "id": str(r["id"]),
        "started_at": r["started_at"].isoformat(),
        "ended_at": r["ended_at"].isoformat() if r["ended_at"] else None,
    }


@router.get("")
async def overview(admin: AdminUser, request: Request) -> dict[str, Any]:
    store = EvalStore(pool(request))
    runs = [_run(r) for r in await store.runs()]
    running = any(r["status"] == "running" for r in runs)
    return {
        "model": EVAL_MODEL,
        "required_overall": REQUIRED_OVERALL,
        "metrics": METRICS,
        "categories": [{"name": n, "tasks": len(t)} for n, t in CATEGORIES.items()],
        "blocker": None if running else await _blocker(request),
        "runs": runs,
        "trend": await store.trend(),
    }


@router.get("/runs/{run_id}")
async def results(admin: AdminUser, request: Request, run_id: uuid.UUID) -> dict[str, Any]:
    """Every task of a run, its scores so far (for one still running, or stopped), and how the
    same tasks did in the full run before it."""
    store = EvalStore(pool(request))
    rows = await store.results(str(run_id))
    before = await store.full_run_before(str(run_id))
    old = await store.results(str(before["id"])) if before else []
    known = {t.name for t in TASKS}  # a task may have been removed since
    return {
        "scores": summarize([r for r in rows if r["task"] in known], full=False),
        "results": [
            {**r, "category": category(r["task"]) if r["task"] in known else "Removed"}
            for r in rows
        ],
        "previous": {
            "id": str(before["id"]),
            "started_at": before["started_at"].isoformat(),
            "tasks": {
                r["task"]: {k: r[k] for k in ("passed", "seconds", "scores")}
                for r in old
                if r["attempt"] == 1
            },
        }
        if before
        else None,
    }


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def start(admin: AdminUser, request: Request, body: StartEval) -> dict[str, str]:
    if body.category is not None and body.category not in CATEGORIES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown category")
    if reason := await _blocker(request):
        raise HTTPException(status.HTTP_409_CONFLICT, reason)
    names = [t.name for t in TASKS if body.category in (None, category(t.name))]
    full = body.category is None
    store = EvalStore(pool(request))
    try:
        run_id = await store.start(
            model=EVAL_MODEL, source="admin", tasks=names, repeat=body.repeat, full=full
        )
    except EvalBusyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    args = ["eval", "--run-id", run_id, "--repeat", str(body.repeat)]
    if not full:
        args += ["--only", ",".join(names)]
    try:
        await asyncio.to_thread(launch, request.app.state.settings, args)
    except OSError as exc:
        await store.finish(run_id, "failed", error=f"could not start: {exc}")
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "could not start") from exc
    return {"id": run_id}


def launch(settings: Settings, args: list[str]) -> None:
    log_dir = settings.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "eval.log").open("w") as out:
        process = subprocess.Popen(  # noqa: S603 - our own command, task names from our list
            [sys.executable, "-c", "from nexus.cli import main; main()", *args],
            cwd=REPO_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    # Collect it when it ends (no zombie), without holding up a server shutdown.
    threading.Thread(target=process.wait, daemon=True).start()


@router.post("/runs/{run_id}/stop", status_code=status.HTTP_202_ACCEPTED)
async def stop(admin: AdminUser, request: Request, run_id: uuid.UUID) -> dict[str, bool]:
    if not await EvalStore(pool(request)).request_stop(str(run_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "this run is not in progress")
    return {"stopping": True}
