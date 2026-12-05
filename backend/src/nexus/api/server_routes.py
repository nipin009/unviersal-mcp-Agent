from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from nexus.api.deps import runtime
from nexus.security.auth import AdminUser, CurrentUser

router = APIRouter(tags=["servers"])


@router.get("/servers")
async def list_servers(_: CurrentUser, request: Request) -> list[dict[str, Any]]:
    return runtime(request).hub.status()


@router.get("/tools")
async def list_tools(user: CurrentUser, request: Request) -> list[dict[str, Any]]:
    rt = runtime(request)
    out = []
    for spec in rt.hub.list_tools():
        if not rt.hub.can_use(spec.server, str(user.id)):
            continue  # another user's connected account
        d = rt.policy.decide(spec)
        out.append(
            {
                "name": spec.qualified_name,
                "server": spec.server,
                "tool": spec.name,
                "title": spec.title,
                "description": spec.description,
                "input_schema": spec.input_schema,
                **d.as_dict(),
            }
        )
    return out


@router.post("/servers/{name}/restart")
async def restart_server(name: str, _: AdminUser, request: Request) -> dict[str, Any]:
    hub = runtime(request).hub
    if name not in hub.servers:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown server")
    await hub.restart_server(name)
    return next(s for s in hub.status() if s["name"] == name)
