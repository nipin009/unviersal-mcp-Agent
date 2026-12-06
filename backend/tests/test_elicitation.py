"""Server-side confirmation (MCP form elicitation) at the hub level."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fakes import ASK
from mcp.types import CallToolResult, ElicitRequest, InputRequiredResult, TextContent
from nexus.mcp.config import ServerConfig
from nexus.mcp.hub import ServerConnection, ToolInputRequired, elicit_responses


class _Session:
    def __init__(self, results: list[Any]) -> None:
        self.results = results
        self.sent: list[dict[str, Any]] = []

    async def call_tool(self, name: str, arguments: dict[str, Any], **kw: Any) -> Any:
        self.sent.append({"name": name, "arguments": arguments, **kw})
        return self.results.pop(0)


class _Client:
    def __init__(self, session: _Session) -> None:
        self.session = session


def _conn(tmp_path: Path, session: _Session, elicitation: bool = True) -> ServerConnection:
    cfg = ServerConfig(name="gmail", transport="http", url="https://x/mcp", elicitation=elicitation)
    conn = ServerConnection(cfg, tmp_path)
    conn._client = _Client(session)  # type: ignore[assignment]
    conn.state = "connected"
    return conn


async def test_input_required_becomes_a_signal_not_a_failure(tmp_path: Path) -> None:
    ask = InputRequiredResult(
        input_requests={"approval_choice": ElicitRequest.model_validate(ASK)},
        request_state="opaque",
    )
    done = CallToolResult(content=[TextContent(type="text", text="5 threads")])
    session = _Session([ask, done])
    conn = _conn(tmp_path, session)

    with pytest.raises(ToolInputRequired) as info:
        await conn.call("search_threads", {"pageSize": 5}, timeout=5)
    need = info.value
    assert need.request_state == "opaque"
    params = need.requests["approval_choice"]["params"]
    assert params["requestedSchema"]["properties"]["approval_choice"]["enum"][0] == "ALLOW_ONCE"
    assert session.sent[0]["allow_input_required"] is True
    assert conn.breaker.allow() and conn.breaker.failures == 0

    answers = elicit_responses(
        {"approval_choice": {"action": "accept", "content": {"approval_choice": "ALLOW_ONCE"}}}
    )
    result = await conn.call(
        "search_threads", {"pageSize": 5}, 5, input_responses=answers, request_state="opaque"
    )
    assert result.content[0].text == "5 threads"  # type: ignore[union-attr]
    resent = session.sent[1]
    assert resent["arguments"] == {"pageSize": 5} and resent["request_state"] == "opaque"
    assert resent["input_responses"]["approval_choice"].content == {"approval_choice": "ALLOW_ONCE"}


def test_answers_other_than_accept_carry_no_content() -> None:
    out = elicit_responses(
        {
            "a": {"action": "decline", "content": {"x": 1}},
            "b": {"action": "bogus"},
            "c": {"action": "accept", "content": {"ok": True}},
        }
    )
    assert out["a"].action == "decline" and out["a"].content is None
    assert out["b"].action == "decline"
    assert out["c"].action == "accept" and out["c"].content == {"ok": True}
