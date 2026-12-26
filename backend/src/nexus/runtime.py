"""Assembles the running system (settings → hub → model → policy → agent)."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Checkpointer

from nexus.agent.context import NOSTREAM, turn_start
from nexus.agent.graph import AgentConfig, AgentState, AuditSink, FileSink, build_agent
from nexus.agent.tool_selection import ToolSelector
from nexus.config import LLMProvider, Settings
from nexus.documents.library import DocumentLibrary
from nexus.documents.tools import DocumentTools
from nexus.llm.catalog import ModelRegistry, parse_model_id
from nexus.llm.factory import create_chat_model, create_embeddings
from nexus.mcp.config import load_config, runtime_env
from nexus.mcp.hub import MCPHub
from nexus.mcp.oauth import TokenStore
from nexus.memory.store import MemoryStore
from nexus.memory.writer import MemoryWriter
from nexus.observability.logging import get_logger
from nexus.schedules.tools import ScheduleTools
from nexus.security.policy import PolicyEngine

log = get_logger(__name__)


def last_turns(messages: Sequence[AnyMessage], n: int) -> list[list[AnyMessage]]:
    """The last `n` user turns, oldest first."""
    out: list[list[AnyMessage]] = []
    rest = list(messages)
    while rest and len(out) < n:
        start = turn_start(rest)
        out.insert(0, rest[start:])
        rest = rest[:start]
    return out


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
    models: ModelRegistry | None = None  # models a conversation can choose from
    selector: ToolSelector | None = None
    _background: set[asyncio.Task[None]] = field(default_factory=set)
    # Memory extraction waiting for a quiet moment: thread -> (task, user, turns to process).
    _pending: dict[str, tuple[asyncio.Task[None], str | None, int]] = field(default_factory=dict)
    _flush: asyncio.Event = field(default_factory=asyncio.Event)
    # Set by the API: True while any agent run is in progress (they share the local model).
    is_busy: Callable[[], bool] = lambda: False

    def after_turn(self, user_id: str | None, thread_id: str) -> None:
        """Schedule memory extraction for a finished turn, once the conversation has been quiet
        for `memory_write_delay_s`; turns finished meanwhile are processed together."""
        if self.memory_writer is None:
            return
        turns = 1
        if (pending := self._pending.pop(thread_id, None)) is not None:
            task, _, waiting = pending
            if task.cancel():  # still waiting: fold its turns into this one
                turns += waiting
        task = asyncio.create_task(
            self._remember_later(user_id, thread_id, turns), name=f"memory:{thread_id}"
        )
        self._pending[thread_id] = (task, user_id, turns)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _remember_later(self, user_id: str | None, thread_id: str, turns: int) -> None:
        delay = self.settings.memory_write_delay_s
        try:
            while True:
                if not self._flush.is_set():
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._flush.wait(), delay)
                if self._flush.is_set() or not self.is_busy():
                    break
        except asyncio.CancelledError:
            return
        entry = self._pending.get(thread_id)
        if entry is not None and entry[0] is asyncio.current_task():
            del self._pending[thread_id]
        await self._remember(user_id, thread_id, turns)

    async def _remember(self, user_id: str | None, thread_id: str, turns: int = 1) -> None:
        assert self.memory_writer is not None
        try:
            state = await self.agent.aget_state({"configurable": {"thread_id": thread_id}})
            messages = (state.values or {}).get("messages", [])
            for turn in last_turns(messages, turns):
                await self.memory_writer.process(user_id, thread_id, turn)
        except Exception as exc:
            log.warning("memory_write_failed", error=f"{type(exc).__name__}: {exc}"[:300])

    async def warm_up(self) -> None:
        """Load the local model and embed the tool list now, so the first message waits for
        neither. Never raises."""
        if self.selector is not None:
            started = time.perf_counter()
            await self.selector.prepare(self.hub.list_tools(None), self.hub.server_descriptions())
            log.info("tools_prepared", seconds=round(time.perf_counter() - started, 1))
        if not self.settings.llm_warmup or type(self.model).__name__ != "ChatOllama":
            return
        started = time.perf_counter()
        try:
            await self.model.with_config(NOSTREAM).ainvoke([HumanMessage("Reply with: ok")])
            log.info("model_warm", seconds=round(time.perf_counter() - started, 1))
        except Exception as exc:
            log.warning("model_warmup_failed", error=f"{type(exc).__name__}: {exc}"[:200])

    async def drain(self) -> None:
        """Run pending background work now and wait for it (CLI exit, shutdown, tests)."""
        self._flush.set()
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)
        self._flush.clear()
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
            "grounded": False,
            "intent": None,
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
    pool: Any = None,
    files: FileSink | None = None,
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
    if pool is not None:  # scheduled tasks are stored in Postgres
        hub.add_local(ScheduleTools(pool, settings.agent_timezone))
    # `store` is None when memory is disabled (see open_memory_store).
    memory = MemoryStore(store, min_score=settings.memory_min_score) if store is not None else None
    chat = chat_model or create_chat_model(settings, provider=provider, model=model)
    models = ModelRegistry(settings, chat)
    if settings.private_model:
        parse_model_id(settings.private_model)  # a typing mistake stops the start, not a chat
    selector = ToolSelector(
        embeddings=_embeddings_or_none(settings),
        top_k=settings.tool_retrieval_top_k,
        threshold=settings.tool_retrieval_threshold,
        pinned=settings.pinned_tools,
    )
    agent = build_agent(
        chat,
        hub,
        policy,
        AgentConfig(
            max_steps=settings.agent_max_steps,
            timezone=settings.agent_timezone,
            tool_result_max_chars=settings.tool_result_max_chars,
            tool_result_max_chars_local=settings.tool_result_max_chars_local,
            planner=settings.agent_planner,
            reflect=settings.agent_reflect,
            ground=settings.agent_ground_answers,
            understand=settings.agent_understand,
            context_budget_tokens=settings.context_budget_tokens,
            recall_k=settings.memory_recall_k,
            workspace_dir=settings.workspace_dir,
            private_model=settings.private_model or None,
        ),
        checkpointer=checkpointer,
        audit=audit,
        selector=selector,
        memory=memory,
        documents=documents,
        models=models.get,
        files=files,
    )
    writer = MemoryWriter(chat, memory) if memory is not None else None
    async with hub:
        rt = Runtime(
            settings, hub, policy, chat, agent, memory, writer, documents, models, selector
        )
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
    from nexus.documents.ocr import OCR
    from nexus.documents.vision import create_vision

    return DocumentLibrary(
        pool,
        emb,
        settings.embedding_model,
        max_pages=settings.documents_max_pages,
        ocr=OCR() if settings.ocr_enabled else None,
        ocr_max_pages=settings.documents_ocr_max_pages,
        vision=create_vision(settings),
    )
