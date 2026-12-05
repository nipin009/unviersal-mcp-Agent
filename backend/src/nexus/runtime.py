"""Assembles the running system (settings → hub → model → policy → agent)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer

from nexus.agent.graph import AgentConfig, AgentState, AuditSink, build_agent
from nexus.agent.tool_selection import ToolSelector
from nexus.config import LLMProvider, Settings
from nexus.llm.factory import create_chat_model, create_embeddings
from nexus.mcp.config import load_config, runtime_env
from nexus.mcp.hub import MCPHub
from nexus.mcp.oauth import TokenStore
from nexus.security.policy import PolicyEngine


@dataclass
class Runtime:
    settings: Settings
    hub: MCPHub
    policy: PolicyEngine
    model: BaseChatModel
    agent: CompiledStateGraph[AgentState, None, AgentState, AgentState]

    @staticmethod
    def new_turn(text: str) -> dict[str, Any]:
        """Input for one user turn (resets the per-turn step counter)."""
        return {
            "messages": [{"role": "user", "content": text}],
            "steps": 0,
            "discovered_tools": [],
            "nudges": 0,
        }


@asynccontextmanager
async def open_runtime(
    settings: Settings,
    *,
    checkpointer: Checkpointer = None,
    provider: LLMProvider | None = None,
    model: str | None = None,
    audit: AuditSink | None = None,
    hub: MCPHub | None = None,
    chat_model: BaseChatModel | None = None,
    token_store: TokenStore | None = None,
) -> AsyncIterator[Runtime]:
    """`hub` / `chat_model` overrides exist for tests and embedding."""
    if hub is None:
        env = {**runtime_env(), "NEXUS_DATABASE_URL": settings.database_url}
        hub = MCPHub(
            load_config(settings.mcp_config_path, env),
            settings.data_dir / "logs",
            token_store=token_store,
        )
    policy = PolicyEngine.from_file(settings.policy_config_path)
    chat = chat_model or create_chat_model(settings, provider=provider, model=model)
    agent = build_agent(
        chat,
        hub,
        policy,
        AgentConfig(
            max_steps=settings.agent_max_steps,
            timezone=settings.agent_timezone,
            tool_result_max_chars=settings.tool_result_max_chars,
        ),
        checkpointer=checkpointer,
        audit=audit,
        selector=ToolSelector(
            embeddings=_embeddings_or_none(settings),
            top_k=settings.tool_retrieval_top_k,
            threshold=settings.tool_retrieval_threshold,
            pinned=settings.pinned_tools,
        ),
    )
    async with hub:
        yield Runtime(settings, hub, policy, chat, agent)


def _embeddings_or_none(settings: Settings) -> Embeddings | None:
    try:
        return create_embeddings(settings)
    except Exception:  # no embedding provider configured: keyword ranking still works
        return None
