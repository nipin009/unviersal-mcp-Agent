"""Real MCP servers over stdio (nexus-core in Python, filesystem via npx)."""

from __future__ import annotations

from pathlib import Path

import pytest
from nexus.config import REPO_ROOT
from nexus.mcp.config import parse_config
from nexus.mcp.hub import MCPHub, result_to_text

pytestmark = pytest.mark.integration


async def test_hub_connects_lists_and_calls(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("alpha")
    cfgs = parse_config(
        {
            "servers": {
                "core": {
                    "transport": "stdio",
                    "command": "python",
                    "args": ["-m", "nexus_core.server"],
                },
                "fs": {
                    "transport": "stdio",
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-filesystem@2.4.1", str(tmp_path)],
                },
                "broken": {"transport": "stdio", "command": "definitely-not-a-binary"},
                "nokey": {
                    "transport": "http",
                    "url": "https://x/mcp",
                    "headers": {"Authorization": "Bearer ${NOPE_TOKEN}"},
                },
            }
        },
        env={"PATH": __import__("os").environ["PATH"]},
    )
    async with MCPHub(cfgs, REPO_ROOT / "data" / "logs") as hub:
        state = {s["name"]: s["state"] for s in hub.status()}
        assert state == {
            "core": "connected",
            "fs": "connected",
            "broken": "failed",
            "nokey": "unavailable",
        }
        names = {t.qualified_name for t in hub.list_tools()}
        assert {"core__time_now", "fs__read_text_file"} <= names
        r = await hub.call_tool("fs__read_text_file", {"path": str(tmp_path / "a.txt")})
        assert result_to_text(r, 100) == "alpha"
        denied = await hub.call_tool("fs__read_text_file", {"path": "/etc/hosts"})
        assert denied.is_error
