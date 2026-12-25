"""OAuth: connect flow (mocked provider), token storage, and the hub using/refreshing grants
against a real streamable-HTTP MCP server that requires bearer tokens."""

from __future__ import annotations

import asyncio
import json
import socket
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import httpx2
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata, OAuthToken
from nexus.api import oauth_routes
from nexus.mcp.config import ServerConfig
from nexus.mcp.hub import MCPHub, ToolNotFoundError
from nexus.mcp.oauth import (
    Grant,
    MemoryTokenStore,
    OAuthClientConfig,
    OAuthError,
    OAuthManager,
    parse_token_response,
)
from nexus.security.auth import User, current_user

RS = "https://mcp.example.test"
AS = "https://auth.example.test"
REDIRECT = "http://localhost:8000/oauth/callback"


# --------------------------------------------------------------------------- token parsing
def test_parse_standard_and_slack_token_responses() -> None:
    t = parse_token_response(200, b'{"access_token":"a","token_type":"bearer","expires_in":60}')
    assert t.access_token == "a" and t.token_type == "Bearer"
    slack = {"ok": True, "authed_user": {"access_token": "xoxp-1", "token_type": "user"}}
    assert parse_token_response(200, json.dumps(slack).encode()).access_token == "xoxp-1"
    with pytest.raises(OAuthError, match="invalid_code"):
        parse_token_response(200, b'{"ok":false,"error":"invalid_code"}')
    with pytest.raises(OAuthError, match="bad"):
        parse_token_response(400, b'{"error":"invalid_grant","error_description":"bad"}')


# --------------------------------------------------------------------------- connect flow
class FakeProvider:
    """Protected resource + authorization server with DCR and PKCE verification."""

    def __init__(self) -> None:
        self.challenge: str | None = None
        self.registered: dict[str, Any] = {}
        self.token_requests: list[dict[str, str]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if url == f"{RS}/mcp" and request.method == "POST":
            return httpx2.Response(
                401,
                headers={"WWW-Authenticate": f'Bearer resource_metadata="{RS}/.well-known/prm"'},
            )
        if url == f"{RS}/.well-known/prm":
            return httpx2.Response(
                200,
                json={
                    "resource": f"{RS}/mcp",
                    "authorization_servers": [AS],
                    "scopes_supported": ["read", "write"],
                },
            )
        if url == f"{AS}/.well-known/oauth-authorization-server":
            return httpx2.Response(
                200,
                json={
                    "issuer": AS,
                    "authorization_endpoint": f"{AS}/authorize",
                    "token_endpoint": f"{AS}/token",
                    "registration_endpoint": f"{AS}/register",
                    "revocation_endpoint": f"{AS}/revoke",
                    "code_challenge_methods_supported": ["S256"],
                    "authorization_response_iss_parameter_supported": True,
                },
            )
        if url == f"{AS}/register":
            self.registered = json.loads(request.content)
            return httpx2.Response(
                201,
                json={
                    **self.registered,
                    "client_id": "dyn-123",
                    "token_endpoint_auth_method": "none",
                },
            )
        if url == f"{AS}/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            import base64
            import hashlib

            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            if base64.urlsafe_b64encode(digest).decode().rstrip("=") != self.challenge:
                return httpx2.Response(
                    400, json={"error": "invalid_grant", "error_description": "PKCE"}
                )
            return httpx2.Response(
                200,
                json={
                    "access_token": "at-1",
                    "refresh_token": "rt-1",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": "read write",
                },
            )
        if url == f"{AS}/revoke":
            return httpx2.Response(200)
        return httpx2.Response(404)


async def _begin(
    provider: FakeProvider, store: MemoryTokenStore
) -> tuple[OAuthManager, dict[str, str]]:
    mgr = OAuthManager(store, REDIRECT, http=httpx2.MockTransport(provider.handler))
    url = await mgr.begin(
        "notes", f"{RS}/mcp", OAuthClientConfig(authorize_params={"prompt": "consent"}), "user-1"
    )
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    provider.challenge = q["code_challenge"]
    return mgr, q


async def test_connect_flow_with_dynamic_registration() -> None:
    provider, store = FakeProvider(), MemoryTokenStore()
    mgr, q = await _begin(provider, store)
    assert q["client_id"] == "dyn-123" and q["redirect_uri"] == REDIRECT
    assert q["resource"] == f"{RS}/mcp" and q["scope"] == "read write" and q["prompt"] == "consent"
    assert q["code_challenge_method"] == "S256"
    assert provider.registered["token_endpoint_auth_method"] == "none"
    assert mgr.pending_server(q["state"]) == "notes"

    grant = await mgr.complete(q["state"], "code-1", iss=AS)
    assert grant.tokens.access_token == "at-1" and grant.owner_user_id == "user-1"
    assert grant.expires_at and grant.expires_at > time.time()
    assert provider.token_requests[0]["resource"] == f"{RS}/mcp"
    assert (await store.load("notes", "user-1")) is not None
    with pytest.raises(OAuthError, match="unknown or expired"):  # state is single use
        await mgr.complete(q["state"], "code-1", iss=AS)

    await mgr.disconnect("notes", "user-1")
    assert await store.load("notes", "user-1") is None


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"iss": "https://evil.test"}, "issuer mismatch"),
        ({"iss": None}, "missing the iss"),
        ({"iss": AS, "error": "access_denied"}, "access_denied"),
    ],
)
async def test_callback_rejects_bad_responses(kwargs: dict[str, Any], match: str) -> None:
    provider = FakeProvider()
    mgr, q = await _begin(provider, MemoryTokenStore())
    with pytest.raises(OAuthError, match=match):
        await mgr.complete(q["state"], "code-1", **kwargs)
    assert provider.token_requests == []  # nothing exchanged


async def test_preregistered_client_skips_registration() -> None:
    provider = FakeProvider()
    mgr = OAuthManager(MemoryTokenStore(), REDIRECT, http=httpx2.MockTransport(provider.handler))
    cfg = OAuthClientConfig(client_id="cid", client_secret="shh", scopes=["read"])
    q = parse_qs(urlparse(await mgr.begin("notes", f"{RS}/mcp", cfg, None)).query)
    assert q["client_id"] == ["cid"] and q["scope"] == ["read"] and provider.registered == {}


# --------------------------------------------------------------------------- hub + real server
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


TOKENS_SEEN: list[str] = []  # the token of every request to the server below


@asynccontextmanager
async def secure_mcp_server() -> AsyncIterator[tuple[str, set[str], list[str]]]:
    """An MCP server that only accepts bearer tokens in `valid`, plus a /token endpoint that
    exchanges refresh token "rt-ok" for a new access token "at-2"."""
    mcp = MCPServer("secure")

    @mcp.tool()
    def whoami() -> str:
        """Return the account name."""
        return "alice@example.test"

    inner = mcp.streamable_http_app()
    valid: set[str] = {"at-1"}
    refreshes: list[str] = []

    async def respond(
        send: Callable[..., Any],
        status: int,
        body: dict[str, Any],
        headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        raw = json.dumps(body).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(b"content-type", b"application/json"), *(headers or [])],
            }
        )
        await send({"type": "http.response.body", "body": raw})

    async def app(
        scope: dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]
    ) -> None:
        if scope["type"] == "http" and scope["path"] == "/token":
            body = b""
            while True:
                msg = await receive()
                body += msg.get("body", b"")
                if not msg.get("more_body"):
                    break
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            refreshes.append(form.get("refresh_token", ""))
            if form.get("grant_type") == "refresh_token" and form.get("refresh_token") == "rt-ok":
                valid.add("at-2")
                await respond(
                    send, 200, {"access_token": "at-2", "token_type": "bearer", "expires_in": 3600}
                )
            else:
                await respond(send, 400, {"error": "invalid_grant"})
            return
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            auth = dict(scope["headers"]).get(b"authorization", b"").decode()
            TOKENS_SEEN.append(auth.removeprefix("Bearer "))
            if auth.removeprefix("Bearer ") not in valid:
                await respond(
                    send,
                    401,
                    {"error": "invalid_token"},
                    [(b"www-authenticate", b'Bearer error="invalid_token"')],
                )
                return
        await inner(scope, receive, send)

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="on")
    )
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn exposes only a flag
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}", valid, refreshes
    finally:
        server.should_exit = True
        await task


def _grant(base: str, access: str, refresh: str | None, expires_at: float | None) -> Grant:
    return Grant(
        server="secure",
        server_url=f"{base}/mcp",
        tokens=OAuthToken(access_token=access, refresh_token=refresh, expires_in=3600),
        expires_at=expires_at,
        client_info=OAuthClientInformationFull(client_id="cid", token_endpoint_auth_method="none"),
        oauth_metadata=OAuthMetadata.model_validate(
            {
                "issuer": base,
                "authorization_endpoint": f"{base}/authorize",
                "token_endpoint": f"{base}/token",
            }
        ),
        owner_user_id="owner-1",
    )


def _cfg(base: str) -> ServerConfig:
    return ServerConfig(
        name="secure", transport="http", url=f"{base}/mcp", auth="oauth", connect_timeout_s=20
    )


def _for(owner: str, base: str, access: str, **kw: Any) -> Grant:
    grant = _grant(base, access, kw.get("refresh"), kw.get("expires_at", time.time() + 3600))
    return grant.model_copy(update={"owner_user_id": owner})


async def test_hub_uses_refreshes_and_loses_grants(tmp_path: Path) -> None:
    async with secure_mcp_server() as (base, valid, refreshes):
        store = MemoryTokenStore()
        hub = MCPHub([_cfg(base)], tmp_path, token_store=store)
        async with hub:
            # 1. Not connected yet.
            assert hub.servers["secure"].state == "needs_auth"
            assert hub.status("owner-1") == []  # not even an admin yet: nothing to show
            hub.note_user("owner-1", True)
            assert hub.status("owner-1")[0]["state"] == "needs_auth"
            assert hub.list_tools("owner-1") == []

            # 2. Valid grant: connects, tools usable by the owner.
            await store.save(_grant(base, "at-1", None, time.time() + 3600))
            conn = await hub.restart_server("secure", "owner-1")
            assert conn.state == "connected", conn.error
            result = await hub.call_tool("secure__whoami", {}, user_id="owner-1")
            assert "alice@example.test" in str(result.content[0])
            assert hub.can_use("secure", "owner-1") and hub.can_use("secure", None)
            assert not hub.can_use("secure", "someone-else")

            # 3. Expired access token + refresh token: refreshed and persisted.
            await store.save(_grant(base, "at-old", "rt-ok", time.time() - 10))
            conn = await hub.restart_server("secure", "owner-1")
            assert conn.state == "connected", conn.error
            assert refreshes == ["rt-ok"]
            saved = await store.load("secure", "owner-1")
            assert (
                saved
                and saved.tokens.access_token == "at-2"
                and saved.tokens.refresh_token == "rt-ok"
            )

            # 4. Revoked and not refreshable: needs sign-in again, no browser flow attempted.
            valid.clear()
            await store.save(_grant(base, "at-revoked", "rt-bad", time.time() - 10))
            conn = await hub.restart_server("secure", "owner-1")
            assert conn.state == "needs_auth" and "connect again" in (conn.error or "")


async def test_everyone_uses_only_their_own_account(tmp_path: Path) -> None:
    async with secure_mcp_server() as (base, valid, _):
        valid |= {"admin-token", "ann-token", "bob-token"}
        store = MemoryTokenStore()
        for owner in ("admin", "ann", "bob"):
            await store.save(_for(owner, base, f"{owner}-token"))
        cfg = _cfg(base).model_copy(update={"guest_tools": ["*"], "cache": {"*": 600}})
        async with MCPHub([cfg], tmp_path, token_store=store) as hub:
            hub.note_user("admin", True)
            await asyncio.gather(*(hub.open_accounts(u) for u in ("admin", "ann", "bob", "ann")))

            async def token_used(user: str) -> str:
                TOKENS_SEEN.clear()
                await hub.call_tool("secure__whoami", {}, user_id=user)
                assert len(set(TOKENS_SEEN)) == 1  # and never from the shared result cache
                return TOKENS_SEEN[0]

            for user in ("ann", "bob", "admin", "ann"):
                assert await token_used(user) == f"{user}-token"
                assert hub.status(user)[0]["oauth"]["owner_user_id"] == user

            # No account of their own: nothing, whoever else has signed in. Admins too.
            await store.delete("secure", "admin")
            await hub.close_account("secure", "admin")
            for user in ("admin", "carl", "", None):
                assert hub.list_tools(user) == [] and not hub.can_use("secure", user)
                TOKENS_SEEN.clear()
                with pytest.raises(ToolNotFoundError):
                    await hub.call_tool("secure__whoami", {}, user_id=user)
                assert TOKENS_SEEN == []
            [shown] = hub.status("carl")
            assert shown["state"] == "needs_auth" and shown["oauth"] is None
            assert "ann" not in str(hub.status("admin"))
            with pytest.raises(ToolNotFoundError):  # a caller that forgot to say who it is
                await hub.call_tool("secure__whoami", {})

            # Not used for a while: closed, and opened again when the user is back.
            hub._accounts["secure", "bob"].used_at -= 3600
            await hub.open_accounts("ann")
            assert ("secure", "bob") not in hub._accounts
            await hub.open_accounts("bob")
            assert await token_used("bob") == "bob-token"


async def test_guests_connect_only_servers_opened_to_them(tmp_path: Path) -> None:
    closed = _cfg("http://x.test").model_copy(update={"name": "closed"})
    opened = _cfg("http://x.test").model_copy(update={"guest_tools": ["*"]})
    async with MCPHub([closed, opened], tmp_path, token_store=MemoryTokenStore()) as hub:
        hub.note_user("admin", True)
        assert not hub.may_connect("closed", "guest") and hub.may_connect("secure", "guest")
        assert hub.may_connect("closed", "admin")
        assert [s["name"] for s in hub.status("guest")] == ["secure"]


async def test_a_sign_in_works_only_in_the_browser_that_started_it() -> None:
    """Otherwise a user could send the provider's link to someone and get their account."""
    for browser in (None, "another"):
        provider, store = FakeProvider(), MemoryTokenStore()
        mgr = OAuthManager(store, REDIRECT, http=httpx2.MockTransport(provider.handler))
        url = await mgr.begin("notes", f"{RS}/mcp", OAuthClientConfig(), "attacker", "mine")
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        provider.challenge = q["code_challenge"]
        assert "mine" not in url
        with pytest.raises(OAuthError, match="another browser"):
            await mgr.complete(q["state"], "victims-code", iss=AS, browser=browser)
        assert provider.token_requests == [] and await store.accounts("attacker") == []


# --------------------------------------------------------------------------- encrypted store
@pytest.mark.integration
async def test_postgres_store_encrypts(tmp_path: Path) -> None:
    from nexus.config import get_settings
    from nexus.db.migrations import migrate
    from nexus.db.pool import create_pool
    from nexus.mcp.oauth import PostgresTokenStore
    from nexus.security.auth import create_user

    base = get_settings().database_url
    pool = create_pool(base.rsplit("/", 1)[0] + "/nexus_test")
    await pool.open(wait=True, timeout=10)
    try:
        await migrate(pool)
        key = Fernet.generate_key().decode()
        store = PostgresTokenStore(pool, key)
        await store.save(
            _grant("https://x.test", "super-secret-token", "rt", None).model_copy(
                update={"owner_user_id": None}
            )
        )
        async with pool.connection() as conn:
            row = await (
                await conn.execute("SELECT ciphertext FROM oauth_grants WHERE server='secure'")
            ).fetchone()
        assert row and b"super-secret-token" not in bytes(row["ciphertext"])
        loaded = await store.load("secure", None)
        assert loaded and loaded.tokens.access_token == "super-secret-token"
        # A different key can't read it, and that degrades to "not connected".
        assert (
            await PostgresTokenStore(pool, Fernet.generate_key().decode()).load("secure", None)
            is None
        )
        await store.delete("secure", None)
        assert await store.load("secure", None) is None

        # Two users on the same server; a row moved to someone else is refused.
        ann, bob = [
            str((await create_user(pool, f"{uuid.uuid4().hex}@t.local", "a long password")).id)
            for _ in range(2)
        ]
        await store.save(_for(ann, "https://x.test", "ann-token"))
        await store.save(_for(bob, "https://x.test", "bob-token"))
        await store.save(_for(ann, "https://x.test", "ann-token-2"))
        mine = await store.load("secure", ann)
        assert mine and mine.tokens.access_token == "ann-token-2"
        assert await store.accounts(bob) == [("secure", bob)]
        assert await store.accounts(None) == []  # neither is an admin
        await store.delete("secure", ann)
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE oauth_grants SET owner_user_id = %s WHERE owner_user_id = %s", (ann, bob)
            )
        assert await store.load("secure", ann) is None
        await store.delete("secure", ann)
    finally:
        await pool.close()


# --------------------------------------------------------------------------- routes
async def test_a_guest_connects_their_own_account_from_their_own_browser(tmp_path: Path) -> None:
    provider, store = FakeProvider(), MemoryTokenStore()
    guest = User(id=uuid.uuid4(), email="g@x.test", display_name="G", is_admin=False)
    cfg = ServerConfig(name="notes", transport="http", url=f"{RS}/mcp", auth="oauth")
    hub = MCPHub(
        [cfg.model_copy(update={"guest_tools": ["*"]}), cfg.model_copy(update={"name": "closed"})],
        tmp_path,
        token_store=store,
    )
    app = FastAPI()
    app.include_router(oauth_routes.router)
    app.state.settings = SimpleNamespace(
        public_url="https://hugo.test", app_url="https://hugo.test"
    )
    app.state.runtime = SimpleNamespace(hub=hub)
    app.state.oauth = OAuthManager(store, REDIRECT, http=httpx2.MockTransport(provider.handler))
    app.dependency_overrides[current_user] = lambda: guest

    def browser() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://hugo.test"
        )

    async with hub, browser() as mine, browser() as victims:
        hub.servers["notes"].config.connect_timeout_s = 1  # the fake provider has no MCP server
        assert (await mine.post("/servers/closed/oauth/start")).status_code == 404
        for client, stored in ((victims, False), (mine, True)):
            r = await mine.post("/servers/notes/oauth/start")
            cookie = r.headers["set-cookie"].lower()
            assert all(x in cookie for x in ("httponly", "secure", "samesite=lax"))
            q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["authorize_url"]).query).items()}
            provider.challenge = q["code_challenge"]
            r = await client.get(
                "/oauth/callback", params={"state": q["state"], "code": "code-1", "iss": AS}
            )
            assert ("another browser" in r.text) is not stored
            assert (await store.load("notes", str(guest.id)) is not None) is stored
        await mine.delete("/servers/notes/oauth")
        assert await store.accounts(str(guest.id)) == []
