"""Declarative MCP server configuration (config/mcp_servers.yaml).

Two shapes are accepted:
  * native:   `servers: {name: {transport: stdio|http, ...}}`
  * standard: `mcpServers: {name: {command|url, type?, ...}}`  (Claude/Cursor style JSON)

`${VAR}` and `${VAR:-default}` are expanded from the environment (plus the built-ins
`REPO_ROOT`, `PYTHON`). A server that references an unset variable without a default is
kept but marked unavailable, so one missing secret never breaks startup.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from nexus.config import REPO_ROOT
from nexus.mcp.backup import BackupConfig
from nexus.mcp.oauth import OAuthClientConfig

# ${VAR} or ${VAR:-default}; the default may itself contain one level of ${OTHER}.
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-((?:[^{}]|\$\{[^{}]*\})*))?\}")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class MCPConfigError(ValueError):
    pass


class IdentityConfig(BaseModel):
    """Learn who the connected account is when the server connects, and tell the model (small
    models guess "my" account's name instead of looking it up)."""

    tool: str  # a read-only tool of this server, called with no arguments
    field: str  # dotted path in its JSON result, e.g. "login" or "user.email"
    note: str = "The connected account is {value}."  # added to the server's description


class ServerConfig(BaseModel):
    name: str
    transport: Literal["stdio", "http", "inprocess"]
    description: str = ""
    enabled: bool = True

    # stdio
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None

    # inprocess: one of our own servers (a module with an MCPServer named `mcp`) run inside this
    # process, for hosts too small for one process per server. `env` is set in this process.
    module: str | None = None

    # http
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    auth: Literal["none", "bearer", "oauth"] = "none"
    oauth: OAuthClientConfig = Field(default_factory=OAuthClientConfig)

    # behaviour
    connect_timeout_s: float = 45.0
    call_timeout_s: float = 120.0
    include_tools: list[str] | None = None  # glob patterns; None = all
    exclude_tools: list[str] = Field(default_factory=list)
    # Tools that accompany any other tool of this server when tool retrieval narrows the set
    # (e.g. Playwright: navigate is useless without snapshot).
    core_tools: list[str] = Field(default_factory=list)
    # General-purpose lookup tools (web search, encyclopedia) offered when a request matches no
    # tool clearly, so that questions about the world are answered from a source rather than
    # from the model's training data (which is dated, and which a small model misreads).
    fallback_tools: list[str] = Field(default_factory=list)
    # Tools (glob patterns) that users who are not admins may use. Empty, the default, keeps a
    # server for admins: every user shares the servers' accounts, files and network.
    # On an OAuth server they use them with their own account, which they connect themselves.
    guest_tools: list[str] = Field(default_factory=list)
    # Results hold the user's own data (mail, files, code). Once a conversation has read some,
    # opening an address the model made up needs the user's approval (see agent/exfil.py).
    # A list names the tools it is true for (glob patterns). Servers signed in with OAuth
    # always count.
    private_data: bool | list[str] = False
    # tool -> optional parameters to hide from the model (simplifies schemas for small models;
    # required parameters are never hidden).
    hide_params: dict[str, list[str]] = Field(default_factory=dict)
    # tool -> parameters always sent with these values, and hidden from the model.
    fixed_params: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # tool -> a shorter description for the model, and tool -> parameter -> the same, for tools
    # whose own text is long and mostly about running the server. Tool selection still ranks by
    # the original description.
    brief: dict[str, str] = Field(default_factory=dict)
    brief_params: dict[str, dict[str, str]] = Field(default_factory=dict)
    # The server may ask the user to confirm a call (MCP form elicitation): declare support,
    # and pause the conversation on an approval card when it asks (Google Workspace servers
    # withhold data from clients that don't).
    elicitation: bool = False
    identity: IdentityConfig | None = None
    # tool glob -> seconds to reuse a result for the same arguments (read-only tools over
    # public data only; see mcp/cache.py). Empty = no caching.
    cache: dict[str, float] = Field(default_factory=dict)
    # tool -> the tool of another server that stands in when it fails (see mcp/backup.py).
    backup: dict[str, BackupConfig] = Field(default_factory=dict)
    # Only stands in for other servers' tools: its own tools are never shown to the model.
    backup_only: bool = False
    # UPI payments by QR code (Swiggy): a call with paymentMethod "UPI" gets generateUPIQR=true
    # and no intentApp, so the server returns a upi://pay link that Nexus shows as a QR code
    # (a phone app intent cannot be scanned from a desktop browser).
    upi_qr: bool = False

    # filled by the loader
    missing_env: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> ServerConfig:
        # Optional headers like `X-Key: ${OPTIONAL_KEY:-}` are dropped when empty.
        self.headers = {k: v for k, v in self.headers.items() if v.strip()}
        if not _NAME.match(self.name):
            raise ValueError(f"server name {self.name!r} must match {_NAME.pattern}")
        if self.transport == "stdio" and not self.command:
            raise ValueError(f"server {self.name!r}: stdio transport needs 'command'")
        if self.transport == "http" and not self.url:
            raise ValueError(f"server {self.name!r}: http transport needs 'url'")
        if self.transport == "inprocess" and not (self.module or "").startswith("nexus_core."):
            raise ValueError(f"server {self.name!r}: inprocess needs a 'module' of nexus_core")
        if self.auth == "oauth" and self.transport != "http":
            raise ValueError(f"server {self.name!r}: auth 'oauth' needs the http transport")
        # Empty optional values (`${X:-}`) mean "not configured".
        self.oauth.client_id = self.oauth.client_id or None
        self.oauth.client_secret = self.oauth.client_secret or None
        return self

    @property
    def available(self) -> bool:
        return self.enabled and not self.missing_env


def _builtins() -> dict[str, str]:
    return {"REPO_ROOT": str(REPO_ROOT), "PYTHON": sys.executable}


def expand(value: Any, missing: set[str], env: dict[str, str]) -> Any:
    if isinstance(value, str):

        def sub(m: re.Match[str]) -> str:
            var, default = m.group(1), m.group(2)
            if env.get(var):
                return env[var]
            if default is not None:
                return str(expand(default, missing, env))
            missing.add(var)
            return ""

        return _VAR.sub(sub, value)
    if isinstance(value, list):
        return [expand(v, missing, env) for v in value]
    if isinstance(value, dict):
        return {k: expand(v, missing, env) for k, v in value.items()}
    return value


def _normalize_standard(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(raw)
    kind = out.pop("type", None)
    if "transport" not in out:
        if kind in ("http", "streamable-http", "streamable_http") or "url" in out:
            out["transport"] = "http"
        else:
            out["transport"] = "stdio"
    return out


def parse_config(data: dict[str, Any], env: dict[str, str] | None = None) -> list[ServerConfig]:
    env = {**_builtins(), **(env if env is not None else dict(os.environ))}
    if "servers" in data:
        entries = data.get("servers") or {}
    elif "mcpServers" in data:
        entries = {k: _normalize_standard(v) for k, v in (data["mcpServers"] or {}).items()}
    else:
        raise MCPConfigError("config must have a top-level 'servers' or 'mcpServers' key")
    if not isinstance(entries, dict):
        raise MCPConfigError("'servers' must be a mapping of name -> server config")

    servers: list[ServerConfig] = []
    for name, raw in entries.items():
        missing: set[str] = set()
        expanded = expand(raw or {}, missing, env)
        if expanded.get("command") == "python":
            expanded["command"] = sys.executable
        try:
            servers.append(
                ServerConfig.model_validate(
                    {**expanded, "name": name, "missing_env": sorted(missing)}
                )
            )
        except ValueError as exc:
            raise MCPConfigError(f"invalid config for server {name!r}: {exc}") from exc
    return servers


def runtime_env(dotenv_path: Path | None = None) -> dict[str, str]:
    """Process environment layered over `.env` (process env wins)."""
    from dotenv import dotenv_values

    file_values = dotenv_values(dotenv_path or REPO_ROOT / ".env")
    merged = {**{k: v for k, v in file_values.items() if v is not None}, **os.environ}
    # Docker Compose's env_file keeps "KEY=   # comment" as the value "# comment": an unset
    # variable must not become a garbage credential.
    return {k: ("" if v.lstrip().startswith("#") else v) for k, v in merged.items()}


def load_config(path: Path, env: dict[str, str] | None = None) -> list[ServerConfig]:
    if not path.exists():
        raise MCPConfigError(f"MCP config not found: {path}")
    data = yaml.safe_load(path.read_text()) or {}
    return parse_config(data, env if env is not None else runtime_env())
