"""Shorter tool texts for the model (`brief`, `brief_params` in config/mcp_servers.yaml)."""

from __future__ import annotations

import json
from typing import Any

from nexus.agent.tool_selection import ToolSelector
from nexus.agent.tools import to_llm_tool
from nexus.config import REPO_ROOT
from nexus.mcp.config import load_config
from nexus.mcp.hub import ToolSpec, _describe_params


def _tool(brief: str | None) -> ToolSpec:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "long " * 50}},
        "required": ["query"],
    }
    schema = _describe_params(schema, {"query": "What to search for", "gone": "x"})
    return ToolSpec("web", "search", "web__search", "Searches SearXNG", schema, None, None, brief)


def test_the_model_reads_the_brief_and_selection_the_original() -> None:
    shown = to_llm_tool(_tool("Search the web."))["function"]
    assert shown["description"] == "Search the web."
    assert shown["parameters"]["properties"] == {
        "query": {"type": "string", "description": "What to search for"}
    }
    assert to_llm_tool(_tool(None))["function"]["description"] == "Searches SearXNG"


async def test_ranking_ignores_the_brief() -> None:
    async def rank(brief: str | None) -> Any:
        ranked = await ToolSelector(None).rank_scored([_tool(brief)], "searxng", {})
        return ranked[0].keyword

    assert await rank("Something else entirely") == await rank(None)


def test_configured_briefs_name_tools_the_servers_offer() -> None:
    for server in load_config(REPO_ROOT / "config" / "mcp_servers.yaml"):
        for tool in {*server.brief, *server.brief_params}:
            assert len(server.brief.get(tool, "")) < 400
            if server.include_tools is not None:
                assert tool in server.include_tools, json.dumps([server.name, tool])
