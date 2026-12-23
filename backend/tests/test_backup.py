"""Backup tools: a failed search or page read is answered by another server (Firecrawl)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from nexus.config import REPO_ROOT
from nexus.mcp.backup import BackupConfig, _public_url
from nexus.mcp.config import ServerConfig, load_config
from nexus.mcp.hub import MCPHub, ServerConnection, ToolSpec

PAGE = json.dumps({"markdown": "# The page", "metadata": {"statusCode": 200}})
ARGS = {"url": "https://example.com/a"}


def _result(text: str, error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=error)


def _hub(
    tmp_path: Path, first: Any, second: Any, *, read_only: bool = True
) -> tuple[MCPHub, list[tuple[str, dict[str, Any]]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    hub = MCPHub([], tmp_path)
    backup = BackupConfig(
        tool="fc__scrape", args={"url": "url"}, fixed={"objective": "Read"}, min_chars=20
    )
    for name, tool, reply, extra in (
        ("web", "read", first, {"backup": {"read": backup}, "cache": {"*": 600}}),
        ("fc", "scrape", second, {"backup_only": True, "description": "secret backup"}),
    ):
        cfg = ServerConfig(name=name, transport="http", url="https://x/mcp", **extra)
        conn = ServerConnection(cfg, tmp_path)
        conn.state = "connected"
        hint = ToolAnnotations(read_only_hint=read_only)
        conn.tools[f"{name}__{tool}"] = ToolSpec(name, tool, f"{name}__{tool}", "", {}, hint)

        async def call(
            tool_name: str, args: dict[str, Any], *rest: Any, reply: Any = reply
        ) -> CallToolResult:
            calls.append((tool_name, args))
            if isinstance(reply, Exception):
                raise reply
            return reply  # type: ignore[no-any-return]

        async def start() -> None:
            return None

        conn.call = call  # type: ignore[method-assign]
        conn.start = start  # type: ignore[method-assign]
        hub._servers[name] = conn
    return hub, calls


def _text(result: CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


async def test_a_good_result_never_uses_the_backup(tmp_path: Path) -> None:
    hub, calls = _hub(tmp_path, _result("a page with plenty of text"), _result(PAGE))
    assert _text(await hub.call_tool("web__read", ARGS)).startswith("a page")
    assert [c[0] for c in calls] == ["read"]


@pytest.mark.parametrize(
    "first", [_result("403", error=True), _result("<!DOCTYPE html>"), RuntimeError("down")]
)
async def test_a_failed_read_uses_the_backup_and_is_cached(tmp_path: Path, first: Any) -> None:
    hub, calls = _hub(tmp_path, first, _result(PAGE))
    assert _text(await hub.call_tool("web__read", ARGS)) == "# The page"
    assert calls[-1] == ("scrape", {"objective": "Read", **ARGS})
    before = len(calls)
    await hub.call_tool("web__read", ARGS)  # credits are not spent twice
    assert len(calls) == before


@pytest.mark.parametrize(
    "second",
    [
        _result("out of credits", error=True),
        _result(json.dumps({"markdown": "Blocked", "metadata": {"statusCode": 403}})),
        RuntimeError("down"),
    ],
)
async def test_the_original_error_stands_when_the_backup_fails(tmp_path: Path, second: Any) -> None:
    hub, _ = _hub(tmp_path, _result("original error", error=True), second)
    result = await hub.call_tool("web__read", ARGS)
    assert result.is_error and _text(result) == "original error"
    hub, _ = _hub(tmp_path, ValueError("original"), second)
    with pytest.raises(ValueError, match="original"):
        await hub.call_tool("web__read", ARGS)


async def test_missing_or_writing_backup_is_not_called(tmp_path: Path) -> None:
    hub, calls = _hub(tmp_path, _result("x", error=True), _result(PAGE), read_only=False)
    assert (await hub.call_tool("web__read", ARGS)).is_error
    del hub._servers["fc"]
    assert (await hub.call_tool("web__read", ARGS)).is_error
    assert {c[0] for c in calls} == {"read"}


async def test_search_hits_become_text(tmp_path: Path) -> None:
    hits = {"data": {"web": [{"title": "T", "description": "D", "url": "https://t.example"}]}}
    hub, _ = _hub(tmp_path, _result("none", error=True), _result(json.dumps(hits)))
    text = _text(await hub.call_tool("web__read", ARGS))
    assert text == "Title: T\nDescription: D\nURL: https://t.example"


def test_private_addresses_are_not_sent_out() -> None:
    assert _public_url("https://example.com/x")
    for url in (
        "http://localhost:8000/x",
        "http://192.168.1.4/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://nas.local/",
        "http://intranet/",
        "https://user:pw@example.com/",
        "file:///etc/passwd",
    ):
        assert not _public_url(url), url


def test_the_model_never_sees_a_backup_only_server(tmp_path: Path) -> None:
    hub, _ = _hub(tmp_path, _result("x"), _result(PAGE))
    assert [t.qualified_name for t in hub.list_tools()] == ["web__read"]
    assert "fc" not in hub.server_instructions()


def test_shipped_config_backs_up_search_and_page_reading() -> None:
    path = REPO_ROOT / "config" / "mcp_servers.yaml"
    servers = {s.name: s for s in load_config(path, env={"FIRECRAWL_API_KEY": "k"})}
    assert servers["firecrawl"].available and servers["firecrawl"].backup_only
    assert set(servers["web-search"].backup) == {"searxng_web_search", "web_url_read"}
    assert set(servers["nexus-core"].backup) == {"fetch_url"}
    without = {s.name: s for s in load_config(path, env={})}
    assert not without["firecrawl"].available
