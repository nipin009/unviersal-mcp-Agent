"""Connect / disconnect OAuth-backed MCP servers.

Every user connects their own account; nobody else, the admin included, can use it.

Flow: the UI calls `POST /servers/{name}/oauth/start`, opens the returned
`authorize_url` in a popup, the provider redirects the browser to `GET /oauth/callback`, we
exchange the code, store the encrypted grant and reconnect the server. The callback is
unauthenticated by necessity (a browser redirect carries no bearer token); the single-use,
unguessable `state` binds it to the start request, and a cookie to the browser that sent it, so a
link passed on to someone else can't bring in that person's account.
"""

from __future__ import annotations

import html
import json
import secrets
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse

from nexus.api.deps import oauth_manager, runtime
from nexus.mcp.oauth import FLOW_TTL_S, OAuthError
from nexus.observability.logging import get_logger
from nexus.security.auth import CurrentUser, User

log = get_logger(__name__)
router = APIRouter(tags=["oauth"])

COOKIE = "hugo_account_signin"
COOKIE_PATH = "/oauth/callback"


def _server_status(request: Request, name: str, user: User) -> dict[str, Any]:
    return next(s for s in runtime(request).hub.status(str(user.id)) if s["name"] == name)


def _oauth_server(request: Request, name: str, user: User) -> Any:
    hub = runtime(request).hub
    conn = hub.servers.get(name)
    if conn is None or not (user.is_admin or hub.may_connect(name, str(user.id))):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown server")
    if conn.config.auth != "oauth":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{name} does not use OAuth")
    if conn.config.missing_env:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{name} is not configured: set {', '.join(conn.config.missing_env)} in .env",
        )
    return conn.config


@router.post("/servers/{name}/oauth/start")
async def oauth_start(
    name: str, user: CurrentUser, request: Request, response: Response
) -> dict[str, str]:
    cfg = _oauth_server(request, name, user)
    browser = secrets.token_urlsafe(32)
    try:
        url = await oauth_manager(request).begin(name, cfg.url, cfg.oauth, str(user.id), browser)
    except OAuthError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    response.set_cookie(
        COOKIE,
        browser,
        max_age=FLOW_TTL_S,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",  # sent on the provider's top-level redirect back to the callback
        secure=request.app.state.settings.public_url.startswith("https://"),
    )
    return {"authorize_url": url}


@router.delete("/servers/{name}/oauth")
async def oauth_disconnect(name: str, user: CurrentUser, request: Request) -> dict[str, Any]:
    _oauth_server(request, name, user)
    await runtime(request).hub.close_account(name, str(user.id))
    await oauth_manager(request).disconnect(name, str(user.id))
    return _server_status(request, name, user)


@router.get("/oauth/callback", response_class=HTMLResponse, include_in_schema=False)
async def oauth_callback(
    request: Request,
    state: str = "",
    code: str | None = None,
    iss: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> HTMLResponse:
    settings = request.app.state.settings
    try:
        grant = await oauth_manager(request).complete(
            state, code, iss, error, error_description, browser=request.cookies.get(COOKIE)
        )
    except OAuthError as exc:
        log.warning("oauth_callback_failed", error=str(exc))
        return _page(settings.app_url, None, str(exc), status.HTTP_400_BAD_REQUEST)
    conn = await runtime(request).hub.restart_server(grant.server, grant.owner_user_id)
    if conn.state != "connected":
        return _page(
            settings.app_url,
            grant.server,
            f"Signed in, but the server did not connect: {conn.error}",
            status.HTTP_502_BAD_GATEWAY,
        )
    return _page(settings.app_url, grant.server, None, status.HTTP_200_OK, tools=len(conn.tools))


def _page(
    app_url: str, server: str | None, error: str | None, code: int, tools: int = 0
) -> HTMLResponse:
    ok = error is None
    title = f"Connected {server}" if ok else "Connection failed"
    detail = f"{tools} tools are now available." if ok else error or ""
    message = json.dumps({"type": "nexus-oauth", "server": server, "ok": ok})
    body = f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:32rem;margin:4rem auto;padding:0 1rem;
color:#18181b}}h1{{font-size:1.25rem}}a{{color:#4f46e5}}</style></head><body>
<h1>{"✅" if ok else "⚠️"} {html.escape(title)}</h1><p>{html.escape(detail)}</p>
<p>You can close this window. <a href="{html.escape(app_url)}">Back to Hugo</a></p>
<script>try{{window.opener&&window.opener.postMessage({message},{json.dumps(app_url)});
{"setTimeout(()=>window.close(),1200);" if ok else ""}}}catch(e){{}}</script></body></html>"""
    return HTMLResponse(body, status_code=code)
