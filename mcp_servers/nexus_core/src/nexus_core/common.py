"""Shared pieces of the Nexus MCP servers: tool annotations, HTTP access to public APIs, and
the entry point that runs a server over stdio or streamable HTTP."""

from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

READ = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
READ_WEB = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

# Identifies the software only: public APIs (Wikipedia, arXiv, ...) ask clients to say who they
# are, but no user or deployment details are sent.
USER_AGENT = "NexusAgent/0.1 (self-hosted MCP assistant)"
TIMEOUT = httpx.Timeout(20.0)


class SourceError(Exception):
    """A public data source failed or returned nothing usable; the message is for the model."""


async def get_json(url: str, params: dict[str, Any] | None = None) -> Any:
    return (await get(url, params)).json()


async def get(
    url: str, params: dict[str, Any] | None = None, timeout: float | None = None
) -> httpx.Response:
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout) if timeout else TIMEOUT,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        ) as client:
            resp = await client.get(url, params=params)
    except httpx.HTTPError as exc:
        raise SourceError(f"{httpx.URL(url).host} is unreachable: {type(exc).__name__}") from exc
    if resp.status_code >= 400:
        raise SourceError(f"{httpx.URL(url).host} answered HTTP {resp.status_code}")
    return resp


def page(text: str, start: int, max_chars: int) -> dict[str, Any]:
    """A window of a long text, with where the next window starts (None at the end)."""
    end = start + max_chars
    return {
        "content": text[start:end],
        "total_chars": len(text),
        "next_start": end if end < len(text) else None,
    }


def run(server: MCPServer, port: int) -> None:
    transport = os.environ.get("NEXUS_CORE_TRANSPORT", "stdio")
    if transport == "stdio":
        server.run("stdio")
    else:
        server.run(
            "streamable-http",
            host=os.environ.get("NEXUS_CORE_HOST", "127.0.0.1"),
            port=int(os.environ.get("NEXUS_CORE_PORT", str(port))),
        )
