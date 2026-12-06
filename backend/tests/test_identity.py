"""`identity`: the hub learns who the connected account is and tells the model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.types import CallToolResult, TextContent
from nexus.mcp.config import IdentityConfig, ServerConfig
from nexus.mcp.hub import ServerConnection


class _Client:
    def __init__(self, result: CallToolResult | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, args: dict[str, Any]) -> CallToolResult:
        self.calls.append((name, args))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _conn(tmp_path: Path) -> ServerConnection:
    cfg = ServerConfig(
        name="github",
        transport="http",
        url="https://x/mcp",
        identity=IdentityConfig(tool="get_me", field="user.login", note="Login: {value}."),
    )
    return ServerConnection(cfg, tmp_path)


async def test_identity_from_text_json(tmp_path: Path) -> None:
    client = _Client(
        CallToolResult(content=[TextContent(type="text", text='{"user": {"login": "octo"}}')])
    )
    assert await _conn(tmp_path)._identity(client) == "Login: octo."  # type: ignore[arg-type]
    assert client.calls == [("get_me", {})]


async def test_identity_failure_is_not_fatal(tmp_path: Path) -> None:
    assert await _conn(tmp_path)._identity(_Client(RuntimeError("down"))) is None  # type: ignore[arg-type]
    missing = _Client(CallToolResult(content=[TextContent(type="text", text="{}")]))
    assert await _conn(tmp_path)._identity(missing) is None  # type: ignore[arg-type]


def test_identity_note_reaches_the_prompt(tmp_path: Path) -> None:
    from nexus.mcp.hub import MCPHub

    hub = MCPHub([], tmp_path)
    conn = _conn(tmp_path)
    conn.state, conn.identity_note = "connected", "Login: octo."
    hub._servers["github"] = conn
    assert "Login: octo." in hub.server_instructions()["github"]
