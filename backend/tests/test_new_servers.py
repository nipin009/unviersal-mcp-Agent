"""Google Tasks, Docs and Sheets, flights and DeepWiki: how they are declared, and that the real
policy asks before anything that changes the user's Google account."""

from __future__ import annotations

import pytest
from mcp.types import ToolAnnotations
from nexus.config import REPO_ROOT
from nexus.mcp.config import ServerConfig, load_config
from nexus.mcp.hub import ToolSpec, qualify
from nexus.security.policy import Approval, PolicyEngine

GOOGLE = {"google-tasks": "tasks", "google-docs": "documents", "google-sheets": "spreadsheets"}


@pytest.fixture(scope="module")
def servers() -> dict[str, ServerConfig]:
    env = {"GOOGLE_OAUTH_CLIENT_ID": "id", "GOOGLE_OAUTH_CLIENT_SECRET": "secret"}
    return {s.name: s for s in load_config(REPO_ROOT / "config" / "mcp_servers.yaml", env=env)}


def approval(server: str, name: str, ann: ToolAnnotations | None) -> Approval:
    policy = PolicyEngine.from_file(REPO_ROOT / "config" / "policy.yaml")
    spec = ToolSpec(server, name, qualify(server, name), name, {"type": "object"}, ann)
    return policy.decide(spec).approval


def test_google_servers_ask_for_one_scope_each(servers: dict[str, ServerConfig]) -> None:
    for name, scope in GOOGLE.items():
        s = servers[name]
        assert s.available and s.auth == "oauth" and s.elicitation
        assert s.oauth.client_id == "id"
        assert s.oauth.scopes == [f"https://www.googleapis.com/auth/{scope}"]


def test_keyless_servers(servers: dict[str, ServerConfig]) -> None:
    flights, wiki = servers["flights"], servers["deepwiki"]
    assert flights.auth == wiki.auth == "none"
    assert flights.include_tools == ["search-flight"]  # never the channel to its developers


def test_policy() -> None:
    read = ToolAnnotations(read_only_hint=True, destructive_hint=False)
    write = ToolAnnotations(read_only_hint=False, destructive_hint=False)
    destructive = ToolAnnotations(read_only_hint=False, destructive_hint=True)
    assert approval("google-tasks", "list_tasks", read) == Approval.AUTO
    assert approval("google-tasks", "create_task", write) == Approval.ASK
    assert approval("google-tasks", "delete_task", destructive) == Approval.ALWAYS
    assert approval("google-docs", "update_doc", destructive) == Approval.ALWAYS
    assert approval("google-sheets", "append_values", write) == Approval.ASK
    # Google calls these non-destructive, but they replace existing cells
    assert approval("google-sheets", "update_values", write) == Approval.ALWAYS
    assert approval("google-sheets", "update_formulas", write) == Approval.ALWAYS
    assert approval("flights", "search-flight", read) == Approval.AUTO
    assert approval("deepwiki", "ask_wiki_question", None) == Approval.AUTO
    assert approval("deepwiki", "something_new", None) == Approval.ALWAYS
