"""MCPHub: connects to many MCP servers, discovers their tools and routes calls.

Design:
  * One supervisor task per server owns the `mcp.Client` context (anyio requires the
    context to be entered and exited in the same task). Calls from any task go through the
    shared, concurrency-safe session.
  * Tools are exposed under namespaced names `<server>__<tool>`.
  * Failures are isolated per server: a failing server is marked `failed`, the rest keep
    working. Transport failures trip a circuit breaker; read-only/idempotent calls are
    retried once after a reconnect (writes are never retried automatically).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import fnmatch
import hashlib
import importlib
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TextIO

import httpx2
from mcp import Client, StdioServerParameters
from mcp.client.stdio import get_default_environment
from mcp.client.streamable_http import streamable_http_client
from mcp.types import (
    CallToolResult,
    ElicitResult,
    Implementation,
    InputRequiredResult,
    TextContent,
    Tool,
    ToolAnnotations,
)
from opentelemetry.trace import Status, StatusCode

from nexus import __version__
from nexus.mcp.backup import BackupConfig, readable
from nexus.mcp.cache import ResultCache, cache_key, ttl_for
from nexus.mcp.config import ServerConfig
from nexus.mcp.local import LocalToolset
from nexus.mcp.oauth import AuthorizationRequired, Grant, StoredGrantAuth, TokenStore
from nexus.mcp.shorten import shorten
from nexus.observability.logging import get_logger
from nexus.observability.tracing import content, run_span, tool_span

log = get_logger(__name__)

ServerState = Literal[
    "disabled", "unavailable", "needs_auth", "connecting", "connected", "failed", "stopped"
]
SEP = "__"
NOBODY = ""  # no user at all: sees the shared servers, never anyone's account
IDLE_S = 1800  # a user's account connections are closed after this long without use
_SAFE = re.compile(r"[^a-zA-Z0-9_-]")


class ToolNotFoundError(KeyError):
    pass


class ServerUnavailableError(RuntimeError):
    pass


class ToolInputRequired(Exception):
    """The server needs the user's answer before it runs the call (MCP form elicitation).

    `requests` maps each input key to the server's request as JSON (`method`, `params` with
    `mode`, `message`, `requestedSchema` or `url`). Call the tool again with the same arguments,
    `request_state` echoed byte for byte, and `input_responses` built by `elicit_responses`.
    Nothing has run on the server yet.
    """

    def __init__(self, tool: str, request_state: str | None, requests: dict[str, Any]) -> None:
        super().__init__(f"{tool} needs the user's confirmation")
        self.tool = tool
        self.request_state = request_state
        self.requests = requests


def elicit_responses(answers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """`{key: {"action": "accept"|"decline"|"cancel", "content": {...}}}` as MCP input responses."""
    out: dict[str, Any] = {}
    for key, a in answers.items():
        action = (
            a.get("action") if a.get("action") in ("accept", "decline", "cancel") else "decline"
        )
        content = (
            a.get("content") if action == "accept" and isinstance(a.get("content"), dict) else None
        )
        out[key] = ElicitResult(action=action, content=content)
    return out


async def _no_live_elicitation(context: Any, params: Any) -> ElicitResult:
    """Declares elicitation support. Requests come back as InputRequiredResult (handled by the
    agent); a server that instead sends a live elicitation request on an older protocol gets a
    decline, because the user can't be asked in the middle of a call."""
    return ElicitResult(action="decline")


def qualify(server: str, tool: str) -> str:
    """`server__tool`, sanitized to the ^[a-zA-Z0-9_-]{1,64}$ form every LLM API accepts."""
    name = _SAFE.sub("_", f"{server}{SEP}{tool}")
    if len(name) > 64:
        digest = hashlib.sha1(name.encode()).hexdigest()[:8]  # noqa: S324 - not security
        name = f"{name[:55]}_{digest}"
    return name


@dataclass(frozen=True)
class ToolSpec:
    server: str
    name: str
    qualified_name: str
    description: str
    input_schema: dict[str, Any]
    annotations: ToolAnnotations | None
    title: str | None = None
    brief: str | None = None  # shown to the model instead of `description`

    @property
    def read_only(self) -> bool:
        return bool(self.annotations and self.annotations.read_only_hint)

    @property
    def retry_safe(self) -> bool:
        a = self.annotations
        return bool(a and (a.read_only_hint or a.idempotent_hint))


@dataclass
class CircuitBreaker:
    threshold: int = 3
    cooldown_s: float = 30.0
    failures: int = 0
    opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        if time.monotonic() - self.opened_at >= self.cooldown_s:
            self.opened_at = None  # half-open: let one attempt through
            self.failures = self.threshold - 1
            return True
        return False

    def success(self) -> None:
        self.failures, self.opened_at = 0, None

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.monotonic()


# Set inside a background retry, so a failed retry does not schedule another loop.
_retrying: contextvars.ContextVar[bool] = contextvars.ContextVar("mcp_retrying", default=False)


@dataclass
class ServerConnection:
    config: ServerConfig
    log_dir: Path
    state: ServerState = "stopped"
    error: str | None = None
    protocol_version: str | None = None
    instructions: str | None = None
    tools: dict[str, ToolSpec] = field(default_factory=dict)  # qualified name -> spec
    connected_at: float | None = None
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    token_store: TokenStore | None = None
    grant: Grant | None = None  # OAuth servers: the stored grant in use
    owner: str | None = None  # OAuth servers: whose account this connection uses
    used_at: float = field(default_factory=time.monotonic)
    identity_note: str | None = None  # who the connected account is (config `identity`)

    _client: Client | None = None
    _task: asyncio.Task[None] | None = None
    _ready: asyncio.Event = field(default_factory=asyncio.Event)
    _stop: asyncio.Event = field(default_factory=asyncio.Event)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _retry: asyncio.Task[None] | None = None
    # After a failed connect (a rate limit, a server briefly down), try again in the
    # background after these many seconds, then give up until restarted by hand.
    retry_delays: tuple[float, ...] = (30, 60, 120, 300, 600)

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def is_connected(self) -> bool:
        return self.state == "connected"

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        cfg = self.config
        if not cfg.enabled:
            self.state = "disabled"
            return
        if cfg.missing_env:
            self.state = "unavailable"
            self.error = f"missing environment variables: {', '.join(cfg.missing_env)}"
            log.warning("mcp_server_unavailable", server=self.name, missing=cfg.missing_env)
            return
        if cfg.auth == "oauth":
            self.grant = (
                await self.token_store.load(self.name, self.owner) if self.token_store else None
            )
            if self.grant is None:
                async with self._lock:
                    await self._stop_task()
                self.state, self.error, self.tools = "needs_auth", "not connected: sign in", {}
                return
        async with self._lock:
            await self._stop_task()
            self._ready, self._stop = asyncio.Event(), asyncio.Event()
            self.state, self.error = "connecting", None
            self._task = asyncio.create_task(self._supervise(), name=f"mcp:{self.name}")
            try:
                await asyncio.wait_for(self._ready.wait(), timeout=cfg.connect_timeout_s)
            except TimeoutError:
                self.state, self.error = (
                    "failed",
                    f"connect timed out after {cfg.connect_timeout_s}s",
                )
                await self._stop_task()
        if self.is_connected:
            log.info(
                "mcp_server_connected",
                server=self.name,
                tools=len(self.tools),
                protocol=self.protocol_version,
            )
        else:
            log.warning("mcp_server_failed", server=self.name, error=self.error)
            if self.state == "failed" and self.retry_delays and not _retrying.get():
                self._schedule_retry()

    def _schedule_retry(self) -> None:
        if self._retry is not None and not self._retry.done():
            return
        self._retry = asyncio.create_task(self._retry_loop(), name=f"mcp-retry:{self.name}")

    async def _retry_loop(self) -> None:
        token = _retrying.set(True)
        try:
            for delay in self.retry_delays:
                await asyncio.sleep(delay)
                if self.state != "failed":  # connected, stopped, or needs sign-in meanwhile
                    return
                log.info("mcp_server_retry", server=self.name, after_s=delay)
                await self.start()
                if self.is_connected:
                    return
        finally:
            _retrying.reset(token)

    async def stop(self) -> None:
        if self._retry is not None and self._retry is not asyncio.current_task():
            self._retry.cancel()
            with contextlib.suppress(BaseException):
                await self._retry
            self._retry = None
        async with self._lock:
            await self._stop_task()
            if self.state not in ("disabled", "unavailable", "needs_auth"):
                self.state = "stopped"

    async def _stop_task(self) -> None:
        if self._task and not self._task.done():
            self._stop.set()
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=10)
            except (TimeoutError, Exception):
                self._task.cancel()
                with contextlib.suppress(BaseException):
                    await self._task
        self._task, self._client = None, None

    def _make_client(self, errlog: TextIO) -> Client:
        cfg = self.config
        info = Implementation(name="nexus", version=__version__)
        kwargs: dict[str, Any] = {"client_info": info}
        if cfg.elicitation:
            kwargs["elicitation_callback"] = _no_live_elicitation
        if cfg.transport == "stdio":
            assert cfg.command
            params = StdioServerParameters(
                command=cfg.command,
                args=cfg.args,
                env={**get_default_environment(), **cfg.env},  # minimal env + own secrets
                cwd=cfg.cwd,
            )
            from mcp.client.stdio import stdio_client

            return Client(stdio_client(params, errlog=errlog), **kwargs)
        if cfg.transport == "inprocess":
            assert cfg.module
            os.environ.update(cfg.env)  # these modules read their settings when imported
            return Client(importlib.import_module(cfg.module).mcp, **kwargs)
        assert cfg.url
        auth = None
        if cfg.auth == "oauth" and self.grant is not None and self.token_store is not None:
            auth = StoredGrantAuth(self.grant, self.token_store)
        http = httpx2.AsyncClient(
            headers=cfg.headers, auth=auth, timeout=httpx2.Timeout(30.0, read=300.0)
        )
        return Client(streamable_http_client(cfg.url, http_client=http), **kwargs)

    async def _supervise(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        with (self.log_dir / f"{self.name}.log").open("a", encoding="utf-8") as errlog:
            try:
                async with self._make_client(errlog) as client:
                    self._client = client
                    self.protocol_version = client.protocol_version
                    self.instructions = client.instructions
                    await self._refresh_tools()
                    self.identity_note = await self._identity(client)
                    self.state, self.connected_at = "connected", time.time()
                    self.breaker.success()
                    self._ready.set()
                    await self._stop.wait()
            except BaseException as exc:
                if _find(exc, AuthorizationRequired):
                    self.state, self.error = "needs_auth", "sign-in expired: connect again"
                else:
                    self.state = "failed"
                    self.error = _describe(exc)
                if isinstance(exc, asyncio.CancelledError):
                    raise
            finally:
                self._client = None
                self._ready.set()

    async def _identity(self, client: Client) -> str | None:
        """The `identity` note for this account (None when not configured or not found)."""
        ident = self.config.identity
        if ident is None:
            return None
        try:
            result = await asyncio.wait_for(client.call_tool(ident.tool, {}), timeout=20)
            data: Any = result.structured_content
            if data is None:
                import json

                data = json.loads(result_to_text(result, 100_000))
            for key in ident.field.split("."):
                data = data[key]
        except Exception as exc:
            log.warning("mcp_identity_unavailable", server=self.name, error=_describe(exc))
            return None
        value = str(data).strip()
        return ident.note.format(value=value) if value else None

    async def _refresh_tools(self) -> None:
        assert self._client is not None
        tools: list[Tool] = []
        cursor: str | None = None
        while True:
            page = await self._client.list_tools(cursor=cursor)
            tools.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                break
        cfg = self.config
        specs: dict[str, ToolSpec] = {}
        for t in tools:
            if cfg.include_tools is not None and not _matches(t.name, cfg.include_tools):
                continue
            if _matches(t.name, cfg.exclude_tools):
                continue
            q = qualify(self.name, t.name)
            schema = dict(t.input_schema or {"type": "object", "properties": {}})
            if hidden := cfg.hide_params.get(t.name):
                schema = _hide_params(schema, hidden)
            if fixed := cfg.fixed_params.get(t.name):
                needed = [p for p in schema.get("required") or [] if p not in fixed]
                schema = _hide_params({**schema, "required": needed}, list(fixed))
            if texts := cfg.brief_params.get(t.name):
                schema = _describe_params(schema, texts)
            specs[q] = ToolSpec(
                server=self.name,
                name=t.name,
                qualified_name=q,
                description=(t.description or t.title or t.name).strip(),
                input_schema=schema,
                annotations=t.annotations,
                title=t.title,
                brief=cfg.brief.get(t.name),
            )
        self.tools = specs

    # ------------------------------------------------------------------ calls
    async def call(
        self,
        tool: str,
        arguments: dict[str, Any],
        timeout: float,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> CallToolResult:
        if not self.breaker.allow():
            raise ServerUnavailableError(
                f"server {self.name!r} is temporarily disabled after repeated failures "
                f"({self.error}); retry later"
            )
        client = self._client
        if client is None or self.state != "connected":
            raise ServerUnavailableError(
                f"server {self.name!r} is {self.state}: {self.error or ''}"
            )
        try:
            if self.config.elicitation:
                # Drive input rounds ourselves: the user answers between agent steps.
                result = await asyncio.wait_for(
                    client.session.call_tool(
                        tool,
                        arguments,
                        input_responses=input_responses,
                        request_state=request_state,
                        allow_input_required=True,
                    ),
                    timeout=timeout,
                )
            else:
                result = await asyncio.wait_for(client.call_tool(tool, arguments), timeout=timeout)
        except TimeoutError:
            self.breaker.failure()
            raise
        except Exception as exc:
            self.breaker.failure()
            self.error = _describe(exc)
            raise
        self.breaker.success()
        if isinstance(result, InputRequiredResult):
            raise ToolInputRequired(
                tool,
                result.request_state,
                {
                    k: r.model_dump(mode="json", by_alias=True, exclude_none=True)
                    for k, r in (result.input_requests or {}).items()
                },
            )
        if not isinstance(result, CallToolResult):
            raise TypeError(f"unexpected result type {type(result).__name__} from {tool}")
        return result


def _describe_params(schema: dict[str, Any], texts: dict[str, str]) -> dict[str, Any]:
    """Shorter parameter descriptions (ServerConfig.brief_params); unknown names are ignored."""
    props = {
        k: {**v, "description": texts[k]} if k in texts and isinstance(v, dict) else v
        for k, v in (schema.get("properties") or {}).items()
    }
    return {**schema, "properties": props}


def _hide_params(schema: dict[str, Any], hidden: list[str]) -> dict[str, Any]:
    required = set(schema.get("required") or [])
    props = {
        k: v
        for k, v in (schema.get("properties") or {}).items()
        if k not in hidden or k in required
    }
    out = {**schema, "properties": props}
    if defs := schema.get("$defs"):  # definitions only the hidden parameters used
        kept: dict[str, Any] = {}
        todo = _refs(props)
        while todo:
            name = todo.pop()
            if name in defs and name not in kept:
                kept[name] = defs[name]
                todo |= _refs(defs[name])
        out["$defs"] = {k: v for k, v in defs.items() if k in kept}
        if not kept:
            del out["$defs"]
    return out


def _refs(node: Any) -> set[str]:
    """Names of the `$defs` entries a JSON schema fragment refers to."""
    if isinstance(node, list):
        return set().union(*(_refs(x) for x in node))
    if not isinstance(node, dict):
        return set()
    out = set().union(*(_refs(v) for v in node.values()))
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        out.add(ref.removeprefix("#/$defs/"))
    return out


def _matches(name: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def _find(exc: BaseException, kind: type[BaseException]) -> bool:
    """Whether `kind` appears anywhere in an exception's group/cause chain."""
    seen: set[int] = set()
    stack = [exc]
    while stack:
        e = stack.pop()
        if id(e) in seen:
            continue
        seen.add(id(e))
        if isinstance(e, kind):
            return True
        if isinstance(e, BaseExceptionGroup):
            stack.extend(e.exceptions)
        stack.extend(x for x in (e.__cause__, e.__context__) if x is not None)
    return False


def _describe(exc: BaseException) -> str:
    # Unwrap anyio/asyncio exception groups to the first real cause.
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    msg = str(exc).strip().splitlines()[0][:300] if str(exc).strip() else ""
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


class MCPHub:
    """Registry of MCP server connections with a unified tool namespace."""

    def __init__(
        self, configs: list[ServerConfig], log_dir: Path, token_store: TokenStore | None = None
    ) -> None:
        self._log_dir = log_dir
        self.token_store = token_store
        # One connection per server; for an OAuth server only its settings and the state "sign
        # in", since each user has an account and a connection of their own in `_accounts`.
        self._servers: dict[str, ServerConnection] = {
            c.name: ServerConnection(c, log_dir) for c in configs
        }
        self._accounts: dict[tuple[str, str | None], ServerConnection] = {}
        self._operator: dict[str, str | None] = {}  # server -> whose account the CLI uses
        self._opening: dict[tuple[str, str | None], asyncio.Task[None]] = {}
        self._local: dict[str, LocalToolset] = {}
        self.cache = ResultCache()
        # Ids of the admin users. Anyone not in it is a guest, so forgetting to fill it takes
        # tools away instead of giving them to strangers.
        self._admins: set[str] = set()

    def add_local(self, toolset: LocalToolset) -> None:
        """Register an in-process tool set (see mcp/local.py)."""
        if toolset.name in self._servers:
            raise ValueError(f"{toolset.name!r} is already an MCP server name")
        self._local[toolset.name] = toolset

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        # One trace for startup, instead of a root trace per SDK initialize/list call.
        with run_span("mcp.connect", {"nexus.servers": len(self._servers)}):
            await asyncio.gather(
                *(s.start() for s in self._servers.values()), self.open_accounts(None)
            )

    async def stop(self) -> None:
        for task in self._opening.values():
            task.cancel()
        await asyncio.gather(*self._opening.values(), return_exceptions=True)
        conns = [*self._servers.values(), *self._accounts.values()]
        await asyncio.gather(*(s.stop() for s in conns), return_exceptions=True)

    async def __aenter__(self) -> MCPHub:
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    async def add_server(self, config: ServerConfig) -> ServerConnection:
        if config.name in self._servers:
            await self._servers[config.name].stop()
        conn = ServerConnection(config, self._log_dir)
        self._servers[config.name] = conn
        await conn.start()
        return conn

    async def remove_server(self, name: str) -> None:
        conn = self._servers.pop(name, None)
        if conn:
            await conn.stop()

    async def restart_server(self, name: str, user_id: str | None = NOBODY) -> ServerConnection:
        """Reconnect a server; an OAuth server with this user's own account."""
        conn = self._servers[name]
        if self._oauth(name) and user_id != NOBODY:
            conn = self._accounts.get((name, user_id)) or self._add_account(name, user_id)
        await conn.start()
        return conn

    # ------------------------------------------------------------------ accounts
    def _oauth(self, server: str) -> bool:
        conn = self._servers.get(server)
        return conn is not None and conn.config.auth == "oauth"

    def _add_account(self, server: str, owner: str | None) -> ServerConnection:
        conn = ServerConnection(
            self._servers[server].config, self._log_dir, token_store=self.token_store, owner=owner
        )
        conn.state = "connecting"
        self._accounts[server, owner] = conn
        if owner is None or self.is_admin(owner):
            self._operator.setdefault(server, owner)
        return conn

    def connection(self, server: str, user_id: str | None = NOBODY) -> ServerConnection | None:
        """The connection a user's calls go through. For an OAuth server that is their own
        account or nothing, never someone else's."""
        if not self._oauth(server):
            return self._servers.get(server)
        if user_id == NOBODY:
            return None
        if user_id is None:  # the local operator (CLI, evals)
            if server not in self._operator:
                return None
            user_id = self._operator[server]
        return self._accounts.get((server, user_id))

    async def open_accounts(self, user_id: str | None, wait_s: float | None = 20) -> None:
        """Connect the accounts this user has signed in to, where that isn't done yet, and
        close those nobody has used for a while. Waits at most `wait_s` (None: not at all)."""
        if self.token_store is None or user_id == NOBODY:
            return
        now = time.monotonic()
        try:
            keys = await self.token_store.accounts(user_id)
        except Exception as exc:  # the other tools work without
            log.warning("mcp_accounts_unavailable", error=_describe(exc))
            return
        if user_id is None:
            for server, owner in keys:
                self._operator.setdefault(server, owner)
        for key in keys:
            if key[0] not in self._servers or not self._oauth(key[0]):
                continue
            if (conn := self._accounts.get(key)) is None:
                conn = self._add_account(*key)
                self._opening[key] = asyncio.create_task(
                    self._open(key, conn), name=f"mcp-account:{key[0]}"
                )
            conn.used_at = now
        for key, conn in list(self._accounts.items()):
            operator = key[0] in self._operator and self._operator[key[0]] == key[1]
            if not operator and now - conn.used_at > IDLE_S and key not in self._opening:
                del self._accounts[key]
                await conn.stop()
        waiting = [self._opening[k] for k in keys if k in self._opening]
        if waiting and wait_s is not None:
            await asyncio.wait(waiting, timeout=wait_s)

    async def _open(self, key: tuple[str, str | None], conn: ServerConnection) -> None:
        try:
            await conn.start()
        except Exception as exc:
            conn.state, conn.error = "failed", _describe(exc)
        finally:
            self._opening.pop(key, None)

    async def close_account(self, server: str, owner: str | None) -> None:
        """Forget a user's connection, after they disconnected the account."""
        if (task := self._opening.get((server, owner))) is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if (conn := self._accounts.pop((server, owner), None)) is not None:
            await conn.stop()
        if server in self._operator and self._operator[server] == owner:
            del self._operator[server]

    def _connections(self, user_id: str | None) -> list[ServerConnection]:
        found = (self.connection(name, user_id) for name in self._servers)
        return [c for c in found if c is not None]

    # ------------------------------------------------------------------ discovery
    @property
    def servers(self) -> dict[str, ServerConnection]:
        return dict(self._servers)

    def list_tools(self, user_id: str | None = NOBODY) -> list[ToolSpec]:
        """Tools of the shared servers and of this user's own accounts."""
        return [
            spec
            for s in self._connections(user_id)
            if s.state == "connected" and not s.config.backup_only
            for spec in s.tools.values()
        ] + [spec for t in self._local.values() for spec in t.tools()]

    def get_tool(self, qualified_name: str, user_id: str | None = NOBODY) -> ToolSpec:
        local = self._local.get(qualified_name.split(SEP, 1)[0])
        if local is not None:
            for spec in local.tools():
                if spec.qualified_name == qualified_name:
                    return spec
        server = self.connection(qualified_name.split(SEP, 1)[0], user_id)
        if server and qualified_name in server.tools:
            return server.tools[qualified_name]
        for s in self._connections(user_id):  # names may have been hashed/sanitized
            if qualified_name in s.tools:
                return s.tools[qualified_name]
        raise ToolNotFoundError(qualified_name)

    def status(self, user_id: str | None = None) -> list[dict[str, Any]]:
        """All servers, OAuth ones with this user's own account; for a guest only those with
        tools for guests, without error details (they name hosts, paths and accounts)."""
        if self.is_admin(user_id):
            return self._status(user_id)
        usable: dict[str, int] = {}
        for spec in self.list_tools(user_id):
            if self.allows(spec, user_id):
                usable[spec.server] = usable.get(spec.server, 0) + 1
        return [
            {**s, "tools": usable.get(s["name"], 0), "error": None}
            for s in self._status(user_id)
            if s["name"] in usable or self.may_connect(s["name"], user_id)
        ]

    def may_connect(self, server: str, user_id: str | None) -> bool:
        """Whether this user may sign in to the server with an account of their own."""
        conn = self._servers.get(server)
        if conn is None or conn.config.auth != "oauth" or conn.state in ("disabled", "unavailable"):
            return False
        return self.is_admin(user_id) or bool(conn.config.guest_tools)

    def not_connected(self, user_id: str | None) -> list[str]:
        """Servers this user could sign in to and hasn't (none for the local operator)."""
        if user_id is None:
            return []
        out = []
        for name in self._servers:
            conn = self.connection(name, user_id)
            if self.may_connect(name, user_id) and (conn is None or conn.state == "needs_auth"):
                out.append(name)
        return out

    def _status(self, user_id: str | None) -> list[dict[str, Any]]:
        return [
            {
                "name": s.name,
                "transport": s.config.transport,
                "state": s.state,
                "error": s.error,
                "protocol_version": s.protocol_version,
                "tools": len(s.tools),
                "description": s.config.description,
                "auth": s.config.auth,
                "oauth": s.grant.summary() if s.grant else None,
            }
            for s in (self.connection(n, user_id) or c for n, c in self._servers.items())
        ] + [
            {
                "name": t.name,
                "transport": "builtin",
                "state": "connected",
                "error": None,
                "protocol_version": None,
                "tools": len(t.tools()),
                "description": t.description,
                "auth": "none",
                "oauth": None,
            }
            for t in self._local.values()
        ]

    def can_use(self, server: str, user_id: str | None) -> bool:
        """OAuth servers act as the account that connected them: a user needs their own.
        `user_id=None` is the local operator (CLI)."""
        return not self._oauth(server) or self.connection(server, user_id) is not None

    def note_user(self, user_id: str, is_admin: bool) -> None:
        """Whether this user is an admin, as the database says now."""
        (self._admins.add if is_admin else self._admins.discard)(user_id)

    def is_admin(self, user_id: str | None) -> bool:
        """`user_id=None` is the local operator (CLI)."""
        return user_id is None or user_id in self._admins

    def allows(self, spec: ToolSpec, user_id: str | None) -> bool:
        """Whether this user's runs may use the tool: admins all but other people's accounts,
        guests only what the config marks as `guest_tools` (and the built-in tools, which
        keep every user's data apart)."""
        if not self.can_use(spec.server, user_id):
            return False
        if self.is_admin(user_id) or spec.server in self._local:
            return True
        conn = self._servers.get(spec.server)
        return conn is not None and _matches(spec.name, conn.config.guest_tools)

    def holds_private_data(self, qualified_name: str) -> bool:
        """Whether a tool's results are the user's own data (see ServerConfig.private_data)."""
        server, _, tool = qualified_name.partition(SEP)
        if server in self._local:
            return getattr(self._local[server], "private_data", True)
        conn = self._servers.get(server)
        if conn is None:  # a server since removed: unknown, so careful
            return True
        private = conn.config.private_data
        if conn.config.auth == "oauth" or private is True:
            return True
        return isinstance(private, list) and _matches(tool, private)

    def reads_own_data(self, qualified_name: str) -> bool:
        """The same, for the servers only: not the built-in tools (uploads, schedules)."""
        server, sep, _ = qualified_name.partition(SEP)
        return bool(sep) and server not in self._local and self.holds_private_data(qualified_name)

    def core_tools(self) -> dict[str, set[str]]:
        """server -> qualified names of its `core_tools` (see ServerConfig)."""
        out = {
            name: {qualify(name, t) for t in s.config.core_tools}
            for name, s in self._servers.items()
            if s.config.core_tools
        }
        out.update({n: {qualify(n, x) for x in t.core_tools} for n, t in self._local.items()})
        return out

    def fallback_tools(self) -> set[str]:
        """Qualified names of the servers' `fallback_tools` (see ServerConfig)."""
        return {
            qualify(name, t) for name, s in self._servers.items() for t in s.config.fallback_tools
        }

    def lookup_tool(self) -> str | None:
        """The first of the servers' `fallback_tools`, in config order: the search the agent
        runs itself for a fact no specific tool covers."""
        for name, s in self._servers.items():
            if s.config.fallback_tools:
                return qualify(name, s.config.fallback_tools[0])
        return None

    def server_descriptions(self) -> dict[str, str]:
        """Operator-written descriptions from config (used for tool retrieval)."""
        out = {name: s.config.description for name, s in self._servers.items()}
        return out | {n: t.description for n, t in self._local.items()}

    def server_instructions(self, user_id: str | None = None) -> dict[str, str]:
        """Config description (operator-written, e.g. sandbox roots) + server's own instructions,
        of the servers this user can use: they name folders and the admin's accounts."""
        out: dict[str, str] = {}
        usable = {spec.server for spec in self.list_tools(user_id) if self.allows(spec, user_id)}
        for s in self._connections(user_id):
            if s.state != "connected" or s.config.backup_only:
                continue
            if not self.is_admin(user_id) and s.name not in usable:
                continue
            parts = [
                p.strip()
                for p in (s.config.description, s.identity_note or "", s.instructions or "")
                if p.strip()
            ]
            if parts:
                out[s.name] = " ".join(parts)[:1500]
        for t in self._local.values():
            out[t.name] = " ".join(p for p in (t.description, t.instructions) if p)[:1500]
        return out

    # ------------------------------------------------------------------ execution
    async def call_tool(
        self,
        qualified_name: str,
        arguments: dict[str, Any],
        timeout: float | None = None,
        *,
        user_id: str | None = NOBODY,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> CallToolResult:
        """Run a tool for a user, with their own account on an OAuth server. Raises
        ToolInputRequired when the server first needs the user's answer; pass it back with
        `input_responses` and `request_state`."""
        spec = self.get_tool(qualified_name, user_id)
        with tool_span(qualified_name, spec.server, arguments) as span:
            try:
                if (local := self._local.get(spec.server)) is not None:
                    result = await asyncio.wait_for(
                        local.call(spec.name, arguments), timeout or 120
                    )
                elif self._oauth(spec.server):  # an account's results are never shared
                    conn = self.connection(spec.server, user_id)
                    if conn is None:
                        raise AuthorizationRequired(spec.server)
                    conn.used_at = time.monotonic()
                    result = await self._call(
                        spec, arguments, timeout, input_responses, request_state, conn
                    )
                else:
                    result, cached = await self._cached_call(
                        spec, arguments, timeout, input_responses, request_state
                    )
                    span.set_attribute("nexus.cached", cached)
            except ToolInputRequired:
                span.set_attribute("nexus.input_required", True)
                raise
            except Exception as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, _describe(exc)))
                raise
            if result.is_error:
                span.set_status(Status(StatusCode.ERROR, "tool returned an error"))
            out = content(result_to_text(result, 8000))
            if out is not None:
                span.set_attribute("output.value", out)
            return result

    async def _cached_call(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
        timeout: float | None,
        input_responses: dict[str, Any] | None,
        request_state: str | None,
    ) -> tuple[CallToolResult, bool]:
        """Call through the result cache when the server declares one; also says if it hit."""
        conn = self._servers.get(spec.server)
        ttl = ttl_for(conn.config.cache, spec.name) if conn and not input_responses else 0.0
        if ttl <= 0:
            return (
                await self._call_or_backup(
                    spec, arguments, timeout, input_responses, request_state
                ),
                False,
            )
        key = cache_key(spec.qualified_name, arguments)
        if (hit := self.cache.get(key)) is not None:
            log.info("mcp_call", tool=spec.qualified_name, is_error=False, ms=0, cached=True)
            return hit, True
        result = await self._call_or_backup(
            spec, arguments, timeout, input_responses, request_state
        )
        self.cache.put(key, result, ttl)
        return result, False

    async def _call_or_backup(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
        timeout: float | None,
        input_responses: dict[str, Any] | None,
        request_state: str | None,
    ) -> CallToolResult:
        """Call the tool; if it fails and has a working `backup`, use that. When the backup
        can't help either, the original result or error stands."""
        conn = self._servers.get(spec.server)
        backup = conn.config.backup.get(spec.name) if conn else None
        if backup is None:
            return await self._call(spec, arguments, timeout, input_responses, request_state)
        result: CallToolResult | None = None
        error: Exception | None = None
        try:
            result = await self._call(spec, arguments, timeout, input_responses, request_state)
        except (AuthorizationRequired, ToolInputRequired):
            raise
        except Exception as exc:
            error = exc
        else:
            text = result_to_text(result, 1_000_000)  # whole: only its length matters
            if not result.is_error and len(text.strip()) >= backup.min_chars:
                return result
        if (other := await self._backup(backup, arguments, timeout)) is not None:
            log.info("mcp_backup_used", tool=spec.qualified_name, backup=backup.tool)
            return other
        if error is not None:
            raise error
        assert result is not None
        return result

    async def _backup(
        self, backup: BackupConfig, arguments: dict[str, Any], timeout: float | None
    ) -> CallToolResult | None:
        args = backup.arguments(arguments)
        if args is None:
            return None
        try:
            spec = self.get_tool(backup.tool)
        except ToolNotFoundError:  # not configured (no key) or not connected
            return None
        if not spec.read_only:
            log.warning("mcp_backup_not_read_only", tool=backup.tool)
            return None
        try:
            result = await self._call(spec, args, timeout)
        except Exception:  # already logged by _call
            return None
        return readable(result, result_to_text(result, 1_000_000))

    async def _call(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
        timeout: float | None,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
        account: ServerConnection | None = None,
    ) -> CallToolResult:
        qualified_name = spec.qualified_name
        conn = account or self._servers[spec.server]
        timeout = timeout or conn.config.call_timeout_s
        if conn.config.upi_qr:
            arguments = upi_by_qr(arguments)
        if fixed := conn.config.fixed_params.get(spec.name):
            arguments = {**arguments, **fixed}
        started = time.perf_counter()
        try:
            try:
                result = await conn.call(
                    spec.name, arguments, timeout, input_responses, request_state
                )
            except (ServerUnavailableError, TimeoutError, ToolInputRequired):
                raise
            except Exception as exc:
                if _find(exc, AuthorizationRequired):
                    conn.state, conn.error = "needs_auth", "sign-in expired: connect again"
                    raise AuthorizationRequired(conn.name) from exc
                if not spec.retry_safe:
                    raise
                log.warning("mcp_call_retry", tool=qualified_name, server=spec.server)
                await conn.start()  # reconnect, then one retry for read-only/idempotent tools
                result = await conn.call(
                    spec.name, arguments, timeout, input_responses, request_state
                )
        except (AuthorizationRequired, ToolInputRequired):
            raise
        except Exception as exc:
            log.warning(
                "mcp_call_failed",
                tool=qualified_name,
                error=_describe(exc),
                ms=round((time.perf_counter() - started) * 1000),
            )
            raise
        log.info(
            "mcp_call",
            tool=qualified_name,
            is_error=bool(result.is_error),
            ms=round((time.perf_counter() - started) * 1000),
        )
        return result


def upi_by_qr(arguments: dict[str, Any]) -> dict[str, Any]:
    """A UPI payment asked for as a scannable QR code (see ServerConfig.upi_qr)."""
    if str(arguments.get("paymentMethod", "")).upper() != "UPI":
        return arguments
    out = {k: v for k, v in arguments.items() if k != "intentApp"}
    out["generateUPIQR"] = True
    return out


def result_to_text(result: CallToolResult, max_chars: int, *, images_shown: bool = False) -> str:
    """Flatten a CallToolResult to text for the LLM (text blocks, else structured JSON).
    `images_shown`: the result's images were saved and are shown to the user in the chat."""
    import json

    parts: list[str] = []
    for block in result.content:
        if isinstance(block, TextContent):
            parts.append(block.text)
        else:
            btype = getattr(block, "type", "content")
            resource = getattr(block, "resource", None)
            if resource is not None and getattr(resource, "text", None):
                parts.append(str(resource.text))
            elif images_shown and btype in ("image", "resource"):
                parts.append("[image: shown to the user in the chat]")
            elif btype == "resource_link":
                parts.append(f"[resource link: {getattr(block, 'uri', '')}]")
            else:
                parts.append(f"[{btype} omitted: {getattr(block, 'mime_type', '')}]")
    text = "\n".join(p for p in parts if p)
    if not text and result.structured_content is not None:
        text = json.dumps(result.structured_content, ensure_ascii=False, default=str)
    if not text:
        text = "(no output)"
    return shorten(text, max_chars)
