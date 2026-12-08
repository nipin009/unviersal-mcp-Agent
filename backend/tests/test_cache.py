"""Tool result cache: repeated read-only calls to public-data servers skip the network."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from nexus.mcp import cache as cache_mod
from nexus.mcp.cache import ResultCache, cache_key, ttl_for
from nexus.mcp.config import ServerConfig
from nexus.mcp.hub import MCPHub, ServerConnection, ToolSpec


def _result(text: str, error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=error)


def _hub(tmp_path: Path, cache: dict[str, float]) -> tuple[MCPHub, list[dict[str, Any]]]:
    cfg = ServerConfig(name="web", transport="http", url="https://x/mcp", cache=cache)
    conn = ServerConnection(cfg, tmp_path)
    for name in ("search", "save"):
        spec = ToolSpec("web", name, f"web__{name}", "", {}, ToolAnnotations(read_only_hint=True))
        conn.tools[spec.qualified_name] = spec
    calls: list[dict[str, Any]] = []
    replies = iter([_result("boom", error=True)] + [_result(f"r{i}") for i in range(10)])

    async def call(name: str, args: dict[str, Any], *rest: Any) -> CallToolResult:
        calls.append({"tool": name, **args})
        return next(replies)

    conn.call = call  # type: ignore[method-assign]
    hub = MCPHub([], tmp_path)
    hub._servers["web"] = conn
    return hub, calls


async def test_repeat_call_is_served_from_cache(tmp_path: Path) -> None:
    hub, calls = _hub(tmp_path, {"search": 600})
    # An error is never stored: the next identical call goes out again.
    assert (await hub.call_tool("web__search", {"q": "a"})).is_error
    first = await hub.call_tool("web__search", {"q": "a"})
    again = await hub.call_tool("web__search", {"q": "a"})
    assert first.content == again.content and len(calls) == 2
    await hub.call_tool("web__search", {"q": "b"})  # other arguments: a new call
    assert len(calls) == 3 and hub.cache.hits == 1


async def test_tools_without_a_rule_are_never_cached(tmp_path: Path) -> None:
    hub, calls = _hub(tmp_path, {"search": 600})
    for _ in range(3):
        await hub.call_tool("web__save", {"x": 1})
    assert len(calls) == 3 and len(hub.cache) == 0


def test_entries_expire_and_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(cache_mod.time, "monotonic", lambda: now[0])
    c = ResultCache(max_entries=2)
    c.put("a", _result("1"), 10)
    now[0] = 109
    assert c.get("a") is not None
    now[0] = 111
    assert c.get("a") is None
    for k in "xyz":
        c.put(k, _result(k), 60)
    assert len(c) == 2 and c.get("x") is None


def test_rules_and_keys() -> None:
    assert ttl_for({"wikipedia_*": 3600, "*": 60}, "wikipedia_search") == 3600
    assert ttl_for({"wikipedia_*": 3600, "*": 60}, "paper_search") == 60
    assert ttl_for({"weather": 900}, "notes_save") == 0
    assert cache_key("t", {"a": 1, "b": 2}) == cache_key("t", {"b": 2, "a": 1})
