"""Liveness and readiness endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response, status

from nexus import __version__

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/health/ready")
async def ready(request: Request, response: Response) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    try:
        from nexus.db.pool import check_database

        checks["database"] = await check_database(request.app.state.pool)
    except Exception as exc:  # report, don't crash
        checks["database"] = {"ok": False, "error": type(exc).__name__}
    rt = getattr(request.app.state, "runtime", None)
    if rt is None:
        checks["agent"] = {"ok": False, "error": "runtime not started"}
    else:
        checks["agent"] = {"ok": True}
        if request.app.state.settings.env != "prod":  # anyone can ask: no details in public
            checks["agent"] |= {
                "servers": {s["name"]: s["state"] for s in rt.hub.status()},
                "tools": len(rt.hub.list_tools()),
            }
    healthy = all(c.get("ok") for c in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if healthy else "degraded", "checks": checks}
