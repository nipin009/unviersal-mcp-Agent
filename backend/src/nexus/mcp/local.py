"""In-process tool sets that sit beside MCP servers in the hub.

They are for tools that must know *who* is calling (per-user data such as uploaded documents),
which an MCP server shared by all users can't see. They share everything else with MCP tools:
namespacing, policy, approval, audit, tracing and tool retrieval. The caller identity comes from
`tool_context`, set by the agent's tools node for the duration of the calls.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from mcp.types import CallToolResult, TextContent

if TYPE_CHECKING:
    from nexus.mcp.hub import ToolSpec


@dataclass(frozen=True)
class ToolContext:
    user_id: str | None
    thread_id: str | None


tool_context: ContextVar[ToolContext | None] = ContextVar("nexus_tool_context", default=None)


def current_context() -> ToolContext:
    return tool_context.get() or ToolContext(None, None)


class LocalToolset(Protocol):
    name: str
    description: str
    instructions: str
    core_tools: list[str]  # unqualified names always offered to the model

    def tools(self) -> list[ToolSpec]: ...

    async def call(self, tool: str, arguments: dict[str, Any]) -> CallToolResult: ...


def text_result(text: str, is_error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)
