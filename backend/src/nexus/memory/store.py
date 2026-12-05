"""Long-term memory: durable facts and preferences about each user, searchable by meaning.

Backed by LangGraph's `AsyncPostgresStore` with a pgvector index (in-memory store in tests),
namespaced per user: ("memories", <user_id>). Every read and write takes the user id, so one
user's memories can never be recalled into another user's conversation.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from langchain_core.embeddings import Embeddings
from langgraph.store.base import BaseStore, Item, SearchItem

from nexus.observability.logging import get_logger

log = get_logger(__name__)

MemoryKind = Literal["fact", "preference", "instruction"]
LOCAL_USER = "local"  # the CLI operator


def namespace(user_id: str | None) -> tuple[str, str]:
    return ("memories", user_id or LOCAL_USER)


@dataclass
class Memory:
    id: str
    text: str
    kind: str
    created_at: str
    updated_at: str
    source_thread: str | None = None
    score: float | None = None

    @classmethod
    def from_item(cls, item: Item | SearchItem) -> Memory:
        v = item.value
        return cls(
            id=item.key,
            text=str(v.get("text", "")),
            kind=str(v.get("kind", "fact")),
            created_at=str(v.get("created_at") or item.created_at.isoformat()),
            updated_at=item.updated_at.isoformat(),
            source_thread=v.get("source_thread"),
            score=getattr(item, "score", None),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "kind": self.kind,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "source_thread": self.source_thread,
        }


class MemoryStore:
    def __init__(self, store: BaseStore, min_score: float = 0.0) -> None:
        # min_score filters `search` results (API search, dedup); recall doesn't depend on it.
        self.store = store
        self.min_score = min_score

    async def search(self, user_id: str | None, query: str, limit: int = 5) -> list[Memory]:
        items = await self.store.asearch(namespace(user_id), query=query[:2000], limit=limit)
        out = [Memory.from_item(i) for i in items]
        return [m for m in out if m.score is None or m.score >= self.min_score]

    async def recall(
        self, user_id: str | None, query: str, k: int = 5, include_all_below: int = 40
    ) -> list[Memory]:
        """Memories for a new request. Embedding similarity separates relevant from irrelevant
        short facts poorly (measured: scores of 0.40-0.60 either way with nomic-embed-text), so
        small collections are included whole (a few hundred tokens). Larger ones: every
        preference/instruction (they apply broadly, capped) plus the top-k facts by meaning."""
        everything = await self.list(user_id, limit=include_all_below + 1)
        if len(everything) <= include_all_below:
            return everything
        standing = [m for m in await self.list(user_id, limit=500) if m.kind != "fact"][:15]
        facts = [m for m in await self.search(user_id, query, limit=k * 3) if m.kind == "fact"]
        return standing + facts[:k]

    async def list(self, user_id: str | None, limit: int = 200) -> list[Memory]:
        items = await self.store.asearch(namespace(user_id), limit=limit)
        return sorted(
            (Memory.from_item(i) for i in items), key=lambda m: m.updated_at, reverse=True
        )

    async def get(self, user_id: str | None, memory_id: str) -> Memory | None:
        item = await self.store.aget(namespace(user_id), memory_id)
        return Memory.from_item(item) if item else None

    async def add(
        self,
        user_id: str | None,
        text: str,
        kind: str = "fact",
        source_thread: str | None = None,
    ) -> str:
        key = uuid.uuid4().hex
        await self.store.aput(
            namespace(user_id),
            key,
            {
                "text": text,
                "kind": kind,
                "source_thread": source_thread,
                "created_at": datetime.now(UTC).isoformat(),
            },
        )
        return key

    async def update(self, user_id: str | None, memory_id: str, text: str) -> bool:
        item = await self.store.aget(namespace(user_id), memory_id)
        if item is None:
            return False
        await self.store.aput(namespace(user_id), memory_id, {**item.value, "text": text})
        return True

    async def delete(self, user_id: str | None, memory_id: str) -> bool:
        if await self.store.aget(namespace(user_id), memory_id) is None:
            return False
        await self.store.adelete(namespace(user_id), memory_id)
        return True


class PrefixedEmbeddings(Embeddings):
    """nomic-embed-text expects task prefixes; other models get the text unchanged."""

    def __init__(self, inner: Embeddings, model_name: str) -> None:
        self.inner = inner
        self.prefixed = "nomic" in model_name.lower()

    def _doc(self, texts: list[str]) -> list[str]:
        return [f"search_document: {t}" for t in texts] if self.prefixed else texts

    def _query(self, text: str) -> str:
        return f"search_query: {text}" if self.prefixed else text

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.inner.embed_documents(self._doc(texts))

    def embed_query(self, text: str) -> list[float]:
        return self.inner.embed_query(self._query(text))

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self.inner.aembed_documents(self._doc(texts))

    async def aembed_query(self, text: str) -> list[float]:
        return await self.inner.aembed_query(self._query(text))


async def index_config(embeddings: Embeddings) -> dict[str, Any]:
    dims = len(await embeddings.aembed_query("dimension probe"))
    return {"dims": dims, "embed": embeddings, "fields": ["text"]}
