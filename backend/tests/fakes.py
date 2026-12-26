"""Test doubles: a scripted chat model and an in-memory MCP hub."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from nexus.mcp.hub import ToolInputRequired, ToolNotFoundError, ToolSpec, qualify
from pydantic import Field


class ScriptedModel(BaseChatModel):
    """Returns the queued AIMessages in order; records what it was sent."""

    script: list[AIMessage]
    seen: list[list[BaseMessage]] = Field(default_factory=list)
    structured: list[Any] = Field(default_factory=list)  # results for with_structured_output
    bound: list[list[str]] = Field(default_factory=list)  # tool names bound on each call

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedModel:  # type: ignore[override]
        self.bound.append([t["function"]["name"] if isinstance(t, dict) else str(t) for t in tools])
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
        self.opened: list[str | None] = []  # users whose accounts a run connected
        self.unconnected: list[str] = []  # accounts the user could sign in to
        self.guests: set[str] = set()  # users who are not admins
        self.guest_tools: set[str] | None = None  # what guests may use (None: everything)
        self.private: set[str] = set()  # tools whose results are the user's own data
        # tool -> confirmation rounds the "server" asks for before running (form elicitation)
        self.asks: dict[str, int] = {}
        self.answers: list[tuple[str, dict[str, Any], str | None]] = []
        self.results: dict[str, CallToolResult] = {}  # tool -> what it returns (default: text)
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

    def add_tool(self, name: str, *, read_only: bool) -> None:
        spec = _spec("demo", name, ToolAnnotations(read_only_hint=read_only))
        self._tools[spec.qualified_name] = spec

    async def __aenter__(self) -> FakeHub:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    @property
    def servers(self) -> dict[str, Any]:
        return {"demo": object()}

    def status(self, user_id: str | None = None) -> list[dict[str, Any]]:
        return [{"name": "demo", "state": "connected", "tools": len(self._tools)}]

    async def open_accounts(self, user_id: str | None, wait_s: float | None = 20) -> None:
        self.opened.append(user_id)

    def list_tools(self, user_id: str | None = "") -> list[ToolSpec]:
        return list(self._tools.values())

    def get_tool(self, name: str, user_id: str | None = "") -> ToolSpec:
        if name not in self._tools:
            raise ToolNotFoundError(name)
        return self._tools[name]

    def can_use(self, server: str, user_id: str | None) -> bool:
        return server not in self.owners or user_id is None or self.owners[server] == user_id

    def note_user(self, user_id: str, is_admin: bool) -> None:
        (self.guests.discard if is_admin else self.guests.add)(user_id)

    def is_admin(self, user_id: str | None) -> bool:
        return user_id not in self.guests

    def allows(self, spec: ToolSpec, user_id: str | None) -> bool:
        return self.can_use(spec.server, user_id) and (
            self.guest_tools is None
            or self.is_admin(user_id)
            or spec.qualified_name in self.guest_tools
        )

    def not_connected(self, user_id: str | None) -> list[str]:
        return self.unconnected

    def holds_private_data(self, qualified_name: str) -> bool:
        return qualified_name in self.private

    def reads_own_data(self, qualified_name: str) -> bool:
        return self.holds_private_data(qualified_name)

    def server_descriptions(self) -> dict[str, str]:
        return {}

    def core_tools(self) -> dict[str, set[str]]:
        return {}

    def fallback_tools(self) -> set[str]:
        return set(getattr(self, "fallback", set()))

    def lookup_tool(self) -> str | None:
        return min(self.fallback_tools(), default=None)

    def server_instructions(self, user_id: str | None = None) -> dict[str, str]:
        return {"demo": "test server"}

    async def call_tool(
        self,
        name: str,
        args: dict[str, Any],
        timeout: float | None = None,
        *,
        user_id: str | None = "",
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> CallToolResult:
        if input_responses is not None:
            answers = {
                k: r.model_dump(mode="json", exclude_none=True) for k, r in input_responses.items()
            }
            self.answers.append((name, answers, request_state))
            choice = (answers.get("approval_choice") or {}).get("content", {})
            if choice.get("approval_choice") == "DENY_ONCE":
                return CallToolResult(content=[TextContent(type="text", text="withheld")])
        if self.asks.get(name, 0) > 0:
            self.asks[name] -= 1
            raise ToolInputRequired(name, f"state-{len(self.answers)}", {"approval_choice": ASK})
        self.calls.append((name, args))
        if name in self.results:
            return self.results[name]
        return CallToolResult(content=[TextContent(type="text", text=f"{name} ok {args}")])


ASK = {
    "method": "elicitation/create",
    "params": {
        "mode": "form",
        "message": "This agent needs permission to read **2 external items**. Allow?",
        "requestedSchema": {
            "type": "object",
            "properties": {
                "approval_choice": {
                    "type": "string",
                    "enum": ["ALLOW_ONCE", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"],
                    "enumNames": ["Allow once", "Always allow this tool", "Don't allow"],
                }
            },
            "required": ["approval_choice"],
        },
    },
}


def _spec(server: str, name: str, ann: ToolAnnotations) -> ToolSpec:
    return ToolSpec(
        server,
        name,
        qualify(server, name),
        f"{name} tool",
        {"type": "object", "properties": {"q": {"type": "string"}}},
        ann,
    )
