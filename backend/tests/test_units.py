from __future__ import annotations

import pytest
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from nexus.agent.tools import clean_schema, to_llm_tool
from nexus.mcp.config import MCPConfigError, parse_config
from nexus.mcp.hub import ToolSpec, qualify, result_to_text
from nexus.security.policy import Approval, PolicyConfig, PolicyEngine, Risk, Rule


# ---------------------------------------------------------------- config
def test_env_expansion_defaults_and_nesting() -> None:
    cfg = parse_config(
        {
            "servers": {
                "fs": {
                    "transport": "stdio",
                    "command": "npx",
                    "args": ["${DIR:-${REPO_ROOT}/ws}", "${TOKEN}"],
                }
            }
        },
        env={"TOKEN": "abc"},
    )[0]
    assert cfg.args[0].endswith("/ws") and cfg.args[1] == "abc" and cfg.available


def test_missing_env_marks_unavailable() -> None:
    cfg = parse_config(
        {
            "servers": {
                "gh": {
                    "transport": "http",
                    "url": "https://x/mcp",
                    "headers": {"Authorization": "Bearer ${GH_TOKEN}"},
                }
            }
        },
        env={},
    )[0]
    assert cfg.missing_env == ["GH_TOKEN"] and not cfg.available


def test_standard_mcpservers_format() -> None:
    cfgs = parse_config(
        {
            "mcpServers": {
                "a": {"command": "uvx", "args": ["x"]},
                "b": {"type": "http", "url": "https://h/mcp"},
            }
        },
        env={},
    )
    assert [(c.name, c.transport) for c in cfgs] == [("a", "stdio"), ("b", "http")]


def test_invalid_config_rejected() -> None:
    with pytest.raises(MCPConfigError):
        parse_config({"servers": {"Bad Name": {"transport": "stdio", "command": "x"}}}, env={})
    with pytest.raises(MCPConfigError):
        parse_config({"servers": {"h": {"transport": "http"}}}, env={})


# ---------------------------------------------------------------- naming / schema / results
def test_qualify_sanitizes_and_bounds_length() -> None:
    assert qualify("my-srv", "do.thing") == "my-srv__do_thing"
    long = qualify("s", "x" * 100)
    assert len(long) <= 64


def test_clean_schema_and_llm_tool() -> None:
    spec = ToolSpec(
        "s",
        "t",
        "s__t",
        "d" * 2000,
        {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object"},
        None,
    )
    tool = to_llm_tool(spec)
    params = tool["function"]["parameters"]
    assert "$schema" not in params and params["properties"] == {}
    assert len(tool["function"]["description"]) <= 1024
    assert clean_schema({"a": [{"$id": "x", "type": "string"}]}) == {"a": [{"type": "string"}]}
    nullable = {
        "anyOf": [{"type": "string"}, {"type": "null"}],
        "default": None,
        "description": "tz",
    }
    assert clean_schema(nullable) == {"type": "string", "description": "tz"}
    union = {"anyOf": [{"type": "string"}, {"type": "integer"}]}
    assert clean_schema(union) == union  # real unions are kept


def test_result_to_text() -> None:
    r = CallToolResult(
        content=[
            TextContent(type="text", text="hi"),
            ImageContent(type="image", data="AA==", mime_type="image/png"),
        ]
    )
    assert result_to_text(r, 100) == "hi\n[image omitted: image/png]"
    r2 = CallToolResult(content=[], structured_content={"a": 1})
    assert result_to_text(r2, 100) == '{"a": 1}'
    assert result_to_text(
        CallToolResult(content=[TextContent(type="text", text="x" * 50)]), 10
    ).startswith("x" * 10 + "\n…[truncated")


# ---------------------------------------------------------------- policy
def _spec(name: str, ann: ToolAnnotations | None, server: str = "s") -> ToolSpec:
    return ToolSpec(server, name, qualify(server, name), "", {}, ann)


@pytest.mark.parametrize(
    ("name", "ann", "risk", "approval"),
    [
        ("search", ToolAnnotations(read_only_hint=True), Risk.READ, Approval.AUTO),
        (
            "create",
            ToolAnnotations(read_only_hint=False, destructive_hint=False),
            Risk.WRITE,
            Approval.ASK,
        ),
        ("delete", ToolAnnotations(read_only_hint=False), Risk.DESTRUCTIVE, Approval.ALWAYS),
        ("anything", None, Risk.DESTRUCTIVE, Approval.ALWAYS),
        (
            "send_email",
            ToolAnnotations(destructive_hint=False),
            Risk.EXTERNAL_COMM,
            Approval.ALWAYS,
        ),
        ("post_message", None, Risk.EXTERNAL_COMM, Approval.ALWAYS),
    ],
)
def test_classification(
    name: str, ann: ToolAnnotations | None, risk: Risk, approval: Approval
) -> None:
    d = PolicyEngine().decide(_spec(name, ann))
    assert (d.risk, d.approval) == (risk, approval)


def test_rules_override_first_match_wins() -> None:
    engine = PolicyEngine(
        PolicyConfig(
            rules=[
                Rule(server="fs", tool=["write_*", "edit_file"], risk=Risk.WRITE),
                Rule(server="*", tool="*", approval=Approval.DENY),
            ]
        )
    )
    assert engine.decide(_spec("write_file", None, "fs")).risk == Risk.WRITE
    assert engine.decide(_spec("write_file", None, "fs")).approval == Approval.ASK
    assert engine.decide(_spec("other", None, "x")).approval == Approval.DENY


def test_runtime_env_drops_compose_comment_values(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from nexus.mcp.config import runtime_env

    monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "# PAT, free")
    monkeypatch.setenv("SOME_REAL_VALUE", "abc#def")
    env = runtime_env(tmp_path / "missing.env")
    assert env["GITHUB_PERSONAL_ACCESS_TOKEN"] == "" and env["SOME_REAL_VALUE"] == "abc#def"
