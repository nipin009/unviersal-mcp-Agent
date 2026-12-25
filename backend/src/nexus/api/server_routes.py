from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from nexus.api.deps import runtime
from nexus.security.auth import AdminUser, CurrentUser

router = APIRouter(tags=["servers"])


@router.get("/servers")
async def list_servers(user: CurrentUser, request: Request) -> list[dict[str, Any]]:
    hub = runtime(request).hub
    await hub.open_accounts(str(user.id), wait_s=None)  # shown as connecting meanwhile
    return hub.status(str(user.id))


@router.get("/tools")
async def list_tools(user: CurrentUser, request: Request) -> list[dict[str, Any]]:
    rt = runtime(request)
    out = []
    await rt.hub.open_accounts(str(user.id), wait_s=8)
    for spec in rt.hub.list_tools(str(user.id)):
        if not rt.hub.allows(spec, str(user.id)):
            continue  # another user's connected account, or for admins only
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
async def restart_server(name: str, user: AdminUser, request: Request) -> dict[str, Any]:
    hub = runtime(request).hub
    if name not in hub.servers:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown server")
    await hub.restart_server(name, str(user.id))
    return next(s for s in hub.status(str(user.id)) if s["name"] == name)
