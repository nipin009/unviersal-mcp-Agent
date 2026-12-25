"""OAuth 2.1 for remote MCP servers (Notion, Slack, Google Workspace, ...).

Two halves:

* **Connect** (`OAuthManager`): a user clicks "Connect". We discover the server's protected
  resource metadata (RFC 9728) and its authorization server metadata (RFC 8414), register a
  client dynamically (RFC 7591) or use a pre-registered one from config, build an authorization
  URL with PKCE (S256) + state (+ RFC 8707 `resource`), and later complete the code exchange
  on `/oauth/callback`, validating state and the RFC 9207 `iss` parameter.
* **Use** (`StoredGrantAuth`): the SDK's `OAuthClientProvider` as the httpx auth of the
  server's connection, seeded from the stored grant (tokens, expiry, client, metadata) so it
  adds the bearer token and refreshes it. It never starts an interactive flow: if a refresh
  fails it raises `AuthorizationRequired` and the server shows as "needs_auth".

Grants are stored encrypted (Fernet, key = NEXUS_SECRET_KEY) and are owned by the user who
connected them: every user has their own account on a server, and only that user's runs use it.

A sign-in is bound to the browser that started it (`browser`, a cookie). Otherwise someone could
start one, send the provider's link to another person, and receive that person's account.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx2
from cryptography.fernet import Fernet, InvalidToken
from mcp.client.auth import OAuthClientProvider
from mcp.client.auth.oauth2 import check_registration_usable
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    create_client_registration_request,
    handle_registration_response,
    issuers_match,
)
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthMetadata,
    OAuthToken,
    ProtectedResourceMetadata,
)
from pydantic import AnyUrl, BaseModel, ValidationError

from nexus.db.pool import Pool
from nexus.observability.logging import get_logger

log = get_logger(__name__)

FLOW_TTL_S = 600


class OAuthError(Exception):
    """A connect/callback step failed; the message is safe to show to the user."""


class AuthorizationRequired(Exception):
    def __init__(self, server: str) -> None:
        super().__init__(f"{server}: sign-in required (connect the account again)")
        self.server = server


# --------------------------------------------------------------------------- config / grant
class OAuthClientConfig(BaseModel):
    """Per-server OAuth options (config/mcp_servers.yaml `oauth:`)."""

    client_id: str | None = None  # pre-registered client; otherwise dynamic registration
    client_secret: str | None = None
    scopes: list[str] | None = None  # default: what the server advertises
    authorize_params: dict[str, str] = {}  # e.g. Google: access_type=offline, prompt=consent
    send_resource: bool = True  # RFC 8707 resource indicator


class Grant(BaseModel):
    server: str
    server_url: str
    tokens: OAuthToken
    expires_at: float | None = None
    client_info: OAuthClientInformationFull
    oauth_metadata: OAuthMetadata
    resource_metadata: ProtectedResourceMetadata | None = None
    owner_user_id: str | None = None
    account: str | None = None  # human hint, e.g. the granted scopes / workspace
    created_at: float = 0.0

    def summary(self) -> dict[str, Any]:
        return {
            "owner_user_id": self.owner_user_id,
            "scopes": (self.tokens.scope or "").split(),
            "expires_at": self.expires_at,
            "refreshable": bool(self.tokens.refresh_token),
            "connected_at": self.created_at,
        }


def _expiry(expires_in: int | None) -> float | None:
    return time.time() + expires_in if expires_in else None


# --------------------------------------------------------------------------- storage
class TokenStore(Protocol):
    """Grants by server and owner: every user has their own account on a server."""

    async def load(self, server: str, owner: str | None) -> Grant | None: ...
    async def save(self, grant: Grant) -> None: ...
    async def delete(self, server: str, owner: str | None) -> None: ...
    async def accounts(self, owner: str | None) -> list[tuple[str, str | None]]:
        """(server, owner) of a user's grants; for None, the local operator, the admins'."""
        ...


class MemoryTokenStore:
    def __init__(self) -> None:
        self._grants: dict[tuple[str, str | None], Grant] = {}

    async def load(self, server: str, owner: str | None) -> Grant | None:
        g = self._grants.get((server, owner))
        return g.model_copy(deep=True) if g else None

    async def save(self, grant: Grant) -> None:
        self._grants[grant.server, grant.owner_user_id] = grant.model_copy(deep=True)

    async def delete(self, server: str, owner: str | None) -> None:
        self._grants.pop((server, owner), None)

    async def accounts(self, owner: str | None) -> list[tuple[str, str | None]]:
        return [k for k in self._grants if k[1] == owner]


class PostgresTokenStore:
    """Grants as Fernet ciphertext in `oauth_grants` (see migration v2)."""

    def __init__(self, pool: Pool, secret_key: str) -> None:
        if not secret_key:
            raise OAuthError("NEXUS_SECRET_KEY is required to store OAuth tokens")
        self._pool = pool
        self._fernet = Fernet(secret_key.encode())

    async def load(self, server: str, owner: str | None) -> Grant | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT ciphertext FROM oauth_grants "
                "WHERE server = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid",
                (server, owner),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        try:
            grant = Grant.model_validate_json(self._fernet.decrypt(bytes(row["ciphertext"])))
        except (InvalidToken, ValidationError) as exc:
            # Wrong/rotated key or an old format: treat as not connected, never crash startup.
            log.warning("oauth_grant_unreadable", server=server, error=type(exc).__name__)
            return None
        if grant.owner_user_id != owner or grant.server != server:
            # The encrypted part says whose it is: a row moved to another user is refused.
            log.error("oauth_grant_wrong_owner", server=server)
            return None
        return grant

    async def save(self, grant: Grant) -> None:
        blob = self._fernet.encrypt(grant.model_dump_json().encode())
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO oauth_grants (server, owner_user_id, ciphertext) VALUES (%s, %s, %s) "
                "ON CONFLICT (server, owner_user_id) DO UPDATE SET "
                "ciphertext = EXCLUDED.ciphertext, updated_at = now()",
                (grant.server, grant.owner_user_id, blob),
            )

    async def delete(self, server: str, owner: str | None) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "DELETE FROM oauth_grants "
                "WHERE server = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid",
                (server, owner),
            )

    async def accounts(self, owner: str | None) -> list[tuple[str, str | None]]:
        async with self._pool.connection() as conn:
            if owner is None:
                cur = await conn.execute(
                    "SELECT server, owner_user_id FROM oauth_grants WHERE owner_user_id IS NULL "
                    "OR owner_user_id IN (SELECT id FROM users WHERE is_admin) ORDER BY created_at"
                )
            else:
                cur = await conn.execute(
                    "SELECT server, owner_user_id FROM oauth_grants "
                    "WHERE owner_user_id = %s::uuid ORDER BY created_at",
                    (owner,),
                )
            rows = await cur.fetchall()
        return [
            (str(r["server"]), str(r["owner_user_id"]) if r["owner_user_id"] else None)
            for r in rows
        ]


# --------------------------------------------------------------------------- runtime auth
class _GrantStorage:
    """SDK `TokenStorage` view of one grant; token refreshes are persisted."""

    def __init__(self, grant: Grant, store: TokenStore) -> None:
        self.grant, self._store = grant, store

    async def get_tokens(self) -> OAuthToken | None:
        return self.grant.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.grant.tokens, self.grant.expires_at = tokens, _expiry(tokens.expires_in)
        await self._store.save(self.grant)
        log.info("oauth_token_refreshed", server=self.grant.server)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.grant.client_info

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.grant.client_info = client_info


class StoredGrantAuth(OAuthClientProvider):
    def __init__(self, grant: Grant, store: TokenStore) -> None:
        self._grant = grant
        server = grant.server

        async def need_sign_in(_url: str) -> None:
            raise AuthorizationRequired(server)

        async def no_callback() -> AuthorizationCodeResult:  # pragma: no cover - unreachable
            raise AuthorizationRequired(server)

        redirect = (grant.client_info.redirect_uris or [AnyUrl("http://localhost/callback")])[0]
        super().__init__(
            server_url=grant.server_url,
            client_metadata=OAuthClientMetadata(redirect_uris=[redirect], scope=grant.tokens.scope),
            storage=_GrantStorage(grant, store),
            redirect_handler=need_sign_in,
            callback_handler=no_callback,
        )

    async def _initialize(self) -> None:
        await super()._initialize()
        # Restore what discovery found at connect time, so refresh uses the real token
        # endpoint (e.g. oauth2.googleapis.com) and the same resource indicator.
        ctx = self.context
        ctx.oauth_metadata = self._grant.oauth_metadata
        ctx.protected_resource_metadata = self._grant.resource_metadata
        ctx.auth_server_url = str(self._grant.oauth_metadata.issuer)
        ctx.token_expiry_time = self._grant.expires_at


# --------------------------------------------------------------------------- connect flow
@dataclass
class _Pending:
    server: str
    server_url: str
    owner_user_id: str | None
    verifier: str
    client: OAuthClientInformationFull
    asm: OAuthMetadata
    prm: ProtectedResourceMetadata | None
    resource: str | None
    redirect_uri: str
    created: float
    browser: str | None = None  # secret of the browser that started the sign-in


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


class OAuthManager:
    def __init__(
        self,
        store: TokenStore,
        redirect_uri: str,
        *,
        http: httpx2.AsyncBaseTransport | None = None,
        client_name: str = "Hugo",
    ) -> None:
        self.store = store
        self.redirect_uri = redirect_uri
        self._transport = http
        self._client_name = client_name
        self._pending: dict[str, _Pending] = {}

    def _http(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            timeout=httpx2.Timeout(20.0),
            transport=self._transport,
            headers={"Accept": "application/json"},
        )

    # ------------------------------------------------------------------ begin
    async def begin(
        self,
        server: str,
        server_url: str,
        cfg: OAuthClientConfig,
        owner_user_id: str | None,
        browser: str | None = None,
    ) -> str:
        """Discover, register and return the URL the user must open to grant access."""
        self._prune()
        async with self._http() as http:
            prm = await self._discover_prm(http, server_url)
            issuer = str(prm.authorization_servers[0]) if prm else None
            asm = await self._discover_asm(http, issuer, server_url)
            if issuer and not issuers_match(str(asm.issuer), issuer):
                raise OAuthError(f"authorization server issuer mismatch: {asm.issuer} != {issuer}")
            if "S256" not in (asm.code_challenge_methods_supported or ["S256"]):
                raise OAuthError("authorization server does not support PKCE S256")
            scope = " ".join(cfg.scopes) if cfg.scopes else _default_scope(prm, asm)
            client = await self._client(http, server, cfg, asm, scope)

        verifier, challenge = _pkce()
        state = secrets.token_urlsafe(32)
        resource = str(prm.resource) if (prm and cfg.send_resource) else None
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": client.client_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if scope:
            params["scope"] = scope
        if resource:
            params["resource"] = resource
        params.update(cfg.authorize_params)
        self._pending[state] = _Pending(
            server=server,
            server_url=server_url,
            owner_user_id=owner_user_id,
            verifier=verifier,
            client=client,
            asm=asm,
            prm=prm,
            resource=resource,
            redirect_uri=self.redirect_uri,
            created=time.time(),
            browser=browser,
        )
        log.info("oauth_flow_started", server=server, issuer=str(asm.issuer), dcr=not cfg.client_id)
        return f"{asm.authorization_endpoint}?{urlencode(params)}"

    async def _discover_prm(
        self, http: httpx2.AsyncClient, server_url: str
    ) -> ProtectedResourceMetadata | None:
        # Prefer the URL the server itself advertises in its 401 challenge.
        hinted: str | None = None
        try:
            probe = await http.post(
                server_url,
                json={"jsonrpc": "2.0", "id": 0, "method": "ping"},
                headers={"Accept": "application/json, text/event-stream"},
            )
            if probe.status_code == 401:
                from mcp.client.auth.utils import extract_resource_metadata_from_www_auth

                hinted = extract_resource_metadata_from_www_auth(probe)
        except httpx2.HTTPError:
            pass
        for url in build_protected_resource_metadata_discovery_urls(hinted, server_url):
            try:
                r = await http.get(url)
            except httpx2.HTTPError:
                continue
            if r.status_code == 200:
                try:
                    return ProtectedResourceMetadata.model_validate_json(r.content)
                except ValidationError:
                    continue
        return None  # legacy server: the authorization server lives at the server's origin

    async def _discover_asm(
        self, http: httpx2.AsyncClient, issuer: str | None, server_url: str
    ) -> OAuthMetadata:
        for url in build_oauth_authorization_server_metadata_discovery_urls(issuer, server_url):
            try:
                r = await http.get(url)
            except httpx2.HTTPError:
                continue
            if r.status_code == 200:
                try:
                    return OAuthMetadata.model_validate_json(r.content)
                except ValidationError:
                    continue
        raise OAuthError("could not discover the authorization server metadata")

    async def _client(
        self,
        http: httpx2.AsyncClient,
        server: str,
        cfg: OAuthClientConfig,
        asm: OAuthMetadata,
        scope: str | None,
    ) -> OAuthClientInformationFull:
        if cfg.client_id:
            return OAuthClientInformationFull(
                client_id=cfg.client_id,
                client_secret=cfg.client_secret or None,
                token_endpoint_auth_method=_secret_method(asm) if cfg.client_secret else "none",
                redirect_uris=[AnyUrl(self.redirect_uri)],
            )
        if asm.registration_endpoint is None:
            raise OAuthError(
                f"{server}: the authorization server does not support dynamic client "
                "registration; create an OAuth client and set its client_id/client_secret"
            )
        metadata = OAuthClientMetadata(
            client_name=self._client_name,
            redirect_uris=[AnyUrl(self.redirect_uri)],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",  # public client + PKCE
            scope=scope,
            application_type="web",
        )
        request = create_client_registration_request(asm, metadata, str(asm.issuer))
        response = await http.send(request)
        try:
            info = await handle_registration_response(response)
            check_registration_usable(info)
        except Exception as exc:
            raise OAuthError(f"client registration failed: {exc}") from exc
        info.issuer = str(asm.issuer)
        return info

    # ------------------------------------------------------------------ complete
    async def complete(
        self,
        state: str,
        code: str | None,
        iss: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
        browser: str | None = None,
    ) -> Grant:
        self._prune()
        pending = self._pending.pop(state, None)
        if pending is None:
            raise OAuthError("unknown or expired sign-in attempt; start again")
        if pending.browser is not None and not secrets.compare_digest(
            pending.browser, browser or ""
        ):
            log.warning("oauth_other_browser", server=pending.server)
            raise OAuthError(
                "this sign-in was started in another browser. If someone sent you the link, "
                "close this page: it would have given them your account"
            )
        if error:
            raise OAuthError(f"{pending.server}: {error} {error_description or ''}".strip())
        if not code:
            raise OAuthError("no authorization code returned")
        # RFC 9207: the response must come from the authorization server we sent the user to.
        expected = str(pending.asm.issuer)
        if iss is not None and not issuers_match(iss, expected):
            raise OAuthError(f"issuer mismatch in authorization response: {iss}")
        if iss is None and pending.asm.authorization_response_iss_parameter_supported:
            raise OAuthError("authorization response is missing the iss parameter")

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending.redirect_uri,
            "code_verifier": pending.verifier,
            "client_id": pending.client.client_id,
        }
        if pending.resource:
            data["resource"] = pending.resource
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        secret = pending.client.client_secret
        if secret and pending.client.token_endpoint_auth_method == "client_secret_basic":
            raw = f"{pending.client.client_id}:{secret}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        elif secret:
            data["client_secret"] = secret
        async with self._http() as http:
            r = await http.post(str(pending.asm.token_endpoint), data=data, headers=headers)
        tokens = parse_token_response(r.status_code, r.content)
        grant = Grant(
            server=pending.server,
            server_url=pending.server_url,
            tokens=tokens,
            expires_at=_expiry(tokens.expires_in),
            client_info=pending.client,
            oauth_metadata=pending.asm,
            resource_metadata=pending.prm,
            owner_user_id=pending.owner_user_id,
            created_at=time.time(),
        )
        await self.store.save(grant)
        log.info("oauth_connected", server=pending.server, scopes=tokens.scope)
        return grant

    async def disconnect(self, server: str, owner: str | None) -> None:
        grant = await self.store.load(server, owner)
        await self.store.delete(server, owner)
        if grant and grant.oauth_metadata.revocation_endpoint:
            # Best effort: tell the provider to revoke (RFC 7009).
            token = grant.tokens.refresh_token or grant.tokens.access_token
            data = {"token": token, "client_id": grant.client_info.client_id}
            if grant.client_info.client_secret:
                data["client_secret"] = grant.client_info.client_secret
            try:
                async with self._http() as http:
                    await http.post(str(grant.oauth_metadata.revocation_endpoint), data=data)
            except httpx2.HTTPError as exc:
                log.warning("oauth_revoke_failed", server=server, error=str(exc)[:200])
        log.info("oauth_disconnected", server=server)

    def pending_server(self, state: str) -> str | None:
        p = self._pending.get(state)
        return p.server if p else None

    def _prune(self) -> None:
        cutoff = time.time() - FLOW_TTL_S
        for k in [k for k, p in self._pending.items() if p.created < cutoff]:
            del self._pending[k]


def _default_scope(prm: ProtectedResourceMetadata | None, asm: OAuthMetadata) -> str | None:
    scopes = (prm.scopes_supported if prm else None) or asm.scopes_supported
    return " ".join(scopes) if scopes else None


def _secret_method(asm: OAuthMetadata) -> str:
    methods = asm.token_endpoint_auth_methods_supported or ["client_secret_basic"]
    return "client_secret_post" if "client_secret_post" in methods else "client_secret_basic"


def parse_token_response(status: int, body: bytes) -> OAuthToken:
    """Standard RFC 6749 token responses, plus Slack's `{"ok": ..., "authed_user": {...}}`."""
    try:
        data: Any = json.loads(body)
    except ValueError as exc:
        raise OAuthError(f"token endpoint returned non-JSON (HTTP {status})") from exc
    if not isinstance(data, dict):
        raise OAuthError(f"unexpected token response (HTTP {status})")
    if status >= 400 or data.get("error") or data.get("ok") is False:
        err = data.get("error_description") or data.get("error") or f"HTTP {status}"
        raise OAuthError(f"token exchange failed: {err}")
    if "access_token" not in data and isinstance(data.get("authed_user"), dict):
        data = data["authed_user"]
    if str(data.get("token_type", "bearer")).lower() in ("bearer", "user", "bot"):
        data["token_type"] = "Bearer"
    try:
        return OAuthToken.model_validate(data)
    except ValidationError as exc:
        raise OAuthError("token response is missing access_token") from exc
