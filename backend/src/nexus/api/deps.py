"""Request-scoped accessors for app state."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, Request, status

from nexus.agent.runs import RunManager
from nexus.db.pool import Pool
from nexus.db.threads import get_thread
from nexus.db.usage import DailyLimitError, DailyUsage, Kind
from nexus.mcp.oauth import OAuthManager
from nexus.runtime import Runtime
from nexus.security.auth import User


def pool(request: Request) -> Pool:
    return request.app.state.pool  # type: ignore[no-any-return]


def runtime(request: Request) -> Runtime:
    rt = getattr(request.app.state, "runtime", None)
    if rt is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "agent runtime not available")
    return rt  # type: ignore[no-any-return]


def oauth_manager(request: Request) -> OAuthManager:
    mgr: OAuthManager | None = getattr(request.app.state, "oauth", None)
    if mgr is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "OAuth is not available")
    return mgr


def runs(request: Request) -> RunManager:
    runtime(request)
    return request.app.state.runs  # type: ignore[no-any-return]


async def take_daily(request: Request, user: User, kind: Kind = "question") -> None:
    """Count one question, upload or voice message of a non-admin; 429 when none is left."""
    if user.is_admin:
        return
    usage: DailyUsage = request.app.state.usage
    try:
        await usage.take(str(user.id), kind)
    except DailyLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc


async def give_back_daily(request: Request, user: User, kind: Kind = "question") -> None:
    if not user.is_admin:
        await request.app.state.usage.give_back(str(user.id), kind)


async def owned_thread(request: Request, user: User, thread_id: uuid.UUID) -> dict[str, Any]:
    thread = await get_thread(pool(request), user.id, thread_id)
    if thread is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "thread not found")
    return thread
