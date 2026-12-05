"""Assembles the running system (settings → hub → model → policy → agent)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Checkpointer

from nexus.agent.context import current_turn
from nexus.agent.graph import AgentConfig, AgentState, AuditSink, build_agent
from nexus.agent.tool_selection import ToolSelector
from nexus.config import LLMProvider, Settings
from nexus.documents.library import DocumentLibrary
from nexus.documents.tools import DocumentTools
from nexus.llm.factory import create_chat_model, create_embeddings
from nexus.mcp.config import load_config, runtime_env
from nexus.mcp.hub import MCPHub
from nexus.mcp.oauth import TokenStore
from nexus.memory.store import MemoryStore
from nexus.memory.writer import MemoryWriter
from nexus.observability.logging import get_logger
from nexus.security.policy import PolicyEngine

log = get_logger(__name__)


@dataclass
class Runtime:
    settings: Settings
    hub: MCPHub
    policy: PolicyEngine
    model: BaseChatModel
    agent: CompiledStateGraph[AgentState, None, AgentState, AgentState]
    memory: MemoryStore | None = None
    memory_writer: MemoryWriter | None = None
    documents: DocumentLibrary | None = None
    _background: set[asyncio.Task[None]] = field(default_factory=set)

    def after_turn(self, user_id: str | None, thread_id: str) -> None:
        """Start background work for a finished turn (memory extraction). Never raises."""
        if self.memory_writer is None:
            return
        task = asyncio.create_task(self._remember(user_id, thread_id), name=f"memory:{thread_id}")
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _remember(self, user_id: str | None, thread_id: str) -> None:
        assert self.memory_writer is not None
        try:
            state = await self.agent.aget_state({"configurable": {"thread_id": thread_id}})
            messages = (state.values or {}).get("messages", [])
            if messages:
                await self.memory_writer.process(user_id, thread_id, current_turn(messages))
        except Exception as exc:
            log.warning("memory_write_failed", error=f"{type(exc).__name__}: {exc}"[:300])

    async def drain(self) -> None:
        """Wait for background work (CLI exit, shutdown, tests)."""
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)
        if self.documents is not None:
            await self.documents.drain()

    @staticmethod
    def new_turn(text: str) -> dict[str, Any]:
        """Input for one user turn (resets the per-turn step counter)."""
        return {
            "messages": [{"role": "user", "content": text}],
            "steps": 0,
            "discovered_tools": [],
            "nudges": 0,
            "reflections": 0,
            "plan": None,
            "memories": [],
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
    store: BaseStore | None = None,
    documents: DocumentLibrary | None = None,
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
    if documents is not None:
        hub.add_local(DocumentTools(documents))
    # `store` is None when memory is disabled (see open_memory_store).
    memory = MemoryStore(store, min_score=settings.memory_min_score) if store is not None else None
    chat = chat_model or create_chat_model(settings, provider=provider, model=model)
    agent = build_agent(
        chat,
        hub,
        policy,
        AgentConfig(
            max_steps=settings.agent_max_steps,
            timezone=settings.agent_timezone,
            tool_result_max_chars=settings.tool_result_max_chars,
            planner=settings.agent_planner,
            reflect=settings.agent_reflect,
            context_budget_tokens=settings.context_budget_tokens,
            recall_k=settings.memory_recall_k,
        ),
        checkpointer=checkpointer,
        audit=audit,
        selector=ToolSelector(
            embeddings=_embeddings_or_none(settings),
            top_k=settings.tool_retrieval_top_k,
            threshold=settings.tool_retrieval_threshold,
            pinned=settings.pinned_tools,
        ),
        memory=memory,
        documents=documents,
    )
    writer = MemoryWriter(chat, memory) if memory is not None else None
    async with hub:
        rt = Runtime(settings, hub, policy, chat, agent, memory, writer, documents)
        try:
            yield rt
        finally:
            await rt.drain()


def _embeddings_or_none(settings: Settings) -> Embeddings | None:
    try:
        return create_embeddings(settings)
    except Exception:  # no embedding provider configured: keyword ranking still works
        return None


async def open_memory_store(pool: Any, settings: Settings) -> BaseStore | None:
    """Postgres + pgvector store for long-term memory; None if embeddings are unavailable."""
    if not settings.memory_enabled:
        return None
    from langgraph.store.postgres.aio import AsyncPostgresStore

    from nexus.memory.store import PrefixedEmbeddings, index_config

    try:
        emb = PrefixedEmbeddings(create_embeddings(settings), settings.embedding_model)
        store = AsyncPostgresStore(pool, index=await index_config(emb))  # type: ignore[arg-type]
        await store.setup()
        return store
    except Exception as exc:
        log.warning("memory_unavailable", error=f"{type(exc).__name__}: {exc}"[:300])
        return None


def open_document_library(pool: Any, settings: Settings) -> DocumentLibrary | None:
    """Uploaded-documents library; None if disabled or embeddings are unavailable."""
    if not settings.documents_enabled:
        return None
    from nexus.memory.store import PrefixedEmbeddings

    try:
        emb = PrefixedEmbeddings(create_embeddings(settings), settings.embedding_model)
    except Exception as exc:
        log.warning("documents_unavailable", error=str(exc)[:200])
        return None
    return DocumentLibrary(
        pool, emb, settings.embedding_model, max_pages=settings.documents_max_pages
    )
