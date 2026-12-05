"""Test doubles: a scripted chat model and an in-memory MCP hub."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from nexus.mcp.hub import ToolNotFoundError, ToolSpec, qualify
from pydantic import Field


class ScriptedModel(BaseChatModel):
    """Returns the queued AIMessages in order; records what it was sent."""

    script: list[AIMessage]
    seen: list[list[BaseMessage]] = Field(default_factory=list)
    structured: list[Any] = Field(default_factory=list)  # results for with_structured_output

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedModel:  # type: ignore[override]
        return self

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        def answer(_: Any) -> Any:
            value = self.structured.pop(0)
            return schema.model_validate(value) if isinstance(value, dict) else value

        return RunnableLambda(answer)

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        self.seen.append(list(messages))
        msg = self.script.pop(0) if self.script else AIMessage("done")
        return ChatResult(generations=[ChatGeneration(message=msg)])


def call(name: str, args: dict[str, Any], id_: str) -> dict[str, Any]:
    return {"name": name, "args": args, "id": id_, "type": "tool_call"}


class FakeHub:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.owners: dict[str, str] = {}  # server -> owning user id (OAuth servers)
        self._tools = {
            s.qualified_name: s
            for s in [
                _spec("demo", "lookup", ToolAnnotations(read_only_hint=True)),
                _spec(
                    "demo", "save", ToolAnnotations(read_only_hint=False, destructive_hint=False)
                ),
                _spec("demo", "wipe", ToolAnnotations(read_only_hint=False, destructive_hint=True)),
            ]
        }

    async def __aenter__(self) -> FakeHub:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    @property
    def servers(self) -> dict[str, Any]:
        return {"demo": object()}

    def status(self) -> list[dict[str, Any]]:
        return [{"name": "demo", "state": "connected", "tools": len(self._tools)}]

    def list_tools(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def get_tool(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise ToolNotFoundError(name)
        return self._tools[name]

    def can_use(self, server: str, user_id: str | None) -> bool:
        return server not in self.owners or user_id is None or self.owners[server] == user_id

    def server_descriptions(self) -> dict[str, str]:
        return {}

    def core_tools(self) -> dict[str, set[str]]:
        return {}

    def server_instructions(self) -> dict[str, str]:
        return {"demo": "test server"}

    async def call_tool(
        self, name: str, args: dict[str, Any], timeout: float | None = None
    ) -> CallToolResult:
        self.calls.append((name, args))
        return CallToolResult(content=[TextContent(type="text", text=f"{name} ok {args}")])


def _spec(server: str, name: str, ann: ToolAnnotations) -> ToolSpec:
    return ToolSpec(
        server,
        name,
        qualify(server, name),
        f"{name} tool",
        {"type": "object", "properties": {"q": {"type": "string"}}},
        ann,
    )
