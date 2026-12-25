"""The light server list for small hosts: our servers inside the API process."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp.server.mcpserver import MCPServer
from nexus.config import REPO_ROOT
from nexus.mcp.config import MCPConfigError, load_config, parse_config
from nexus.mcp.hub import MCPHub, result_to_text


async def test_inprocess_server_and_fixed_params(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nexus_core.maps_server as module

    server = MCPServer("t")

    @server.tool()
    def find(query: str, lane: str, limit: int = 9) -> str:
        return f"{query}|{lane}|{limit}"

    monkeypatch.setattr(module, "mcp", server)
    entry = {
        "transport": "inprocess",
        "module": "nexus_core.maps_server",
        "fixed_params": {"find": {"lane": "instant", "limit": 5}},
    }
    async with MCPHub(parse_config({"servers": {"s": entry}}, env={}), tmp_path) as hub:
        spec = hub.get_tool("s__find", None)
        assert list(spec.input_schema["properties"]) == ["query"]
        assert spec.input_schema["required"] == ["query"]
        r = await hub.call_tool("s__find", {"query": "q", "lane": "ultra"})
        assert result_to_text(r, 100) == "q|instant|5"


def test_inprocess_runs_only_our_own_modules() -> None:
    entry = {"transport": "inprocess", "module": "os"}
    with pytest.raises(MCPConfigError):
        parse_config({"servers": {"s": entry}}, env={})


def test_light_list_starts_no_processes_and_holds_no_accounts() -> None:
    servers = load_config(REPO_ROOT / "config" / "mcp_servers.light.yaml", env={})
    assert {s.name for s in servers} >= {"nexus-core", "research", "maps", "reports", "web-search"}
    assert all(s.transport != "stdio" and s.auth == "none" for s in servers)
    core = next(s for s in servers if s.name == "nexus-core")
    assert core.include_tools and not any("note" in t or "task" in t for t in core.include_tools)
