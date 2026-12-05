"""Per-user document library in Postgres + pgvector.

Upload -> `documents` row (status=processing) -> background ingestion: extract page text,
chunk, embed (batched), store -> status=ready (or error with a reason for the user).
Search is hybrid: pgvector cosine distance + Postgres full-text rank, fused with reciprocal rank
fusion, so both paraphrased questions and exact terms (codes, names, numbers) are found.
Everything is scoped by user; documents can be attached to a conversation (thread).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from langchain_core.embeddings import Embeddings

from nexus.db.pool import Pool
from nexus.documents.pdf import DocumentError, chunk_pages, extract_pages
from nexus.observability.logging import get_logger

log = get_logger(__name__)

EMBED_BATCH = 32
RRF_K = 60
_WORD = re.compile(r"[\w][\w.\-/]*", re.UNICODE)


@dataclass
class Document:
    id: str
    user_id: str | None
    thread_id: str | None
    filename: str
    status: str
    error: str | None
    pages: int
    chunks: int
    size_bytes: int
    created_at: datetime

    @classmethod
    def from_row(cls, r: dict[str, Any]) -> Document:
        return cls(
            id=str(r["id"]),
            user_id=str(r["user_id"]) if r["user_id"] else None,
            thread_id=str(r["thread_id"]) if r["thread_id"] else None,
            filename=r["filename"],
            status=r["status"],
            error=r["error"],
            pages=r["pages"],
            chunks=r["chunks"],
            size_bytes=r["size_bytes"],
            created_at=r["created_at"],
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "thread_id": self.thread_id,
            "filename": self.filename,
            "status": self.status,
            "error": self.error,
            "pages": self.pages,
            "chunks": self.chunks,
            "size_bytes": self.size_bytes,
            "created_at": self.created_at.isoformat(),
        }


@dataclass
class Hit:
    document_id: str
    filename: str
    page_start: int
    page_end: int
    text: str
    score: float

    @property
    def cite(self) -> str:
        pages = (
            f"p. {self.page_start}"
            if self.page_start == self.page_end
            else f"pp. {self.page_start}-{self.page_end}"
        )
        return f"{self.filename}, {pages}"


_COLS = "id, user_id, thread_id, filename, status, error, pages, chunks, size_bytes, created_at"
_USER = "user_id IS NOT DISTINCT FROM %(uid)s::uuid"


class DocumentLibrary:
    def __init__(
        self,
        pool: Pool,
        embeddings: Embeddings,
        embed_model: str,
        max_pages: int = 500,
        max_chunks: int = 3000,
    ) -> None:
        self.pool = pool
        self.embeddings = embeddings
        self.embed_model = embed_model
        self.max_pages = max_pages
        self.max_chunks = max_chunks
        self._tasks: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------ catalogue
    async def create(
        self, user_id: str | None, thread_id: str | None, filename: str, data: bytes
    ) -> Document:
        """Register an upload and start ingesting it in the background."""
        doc_id = str(uuid.uuid4())
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"INSERT INTO documents (id, user_id, thread_id, filename, status, size_bytes, "
                    f"embed_model) VALUES (%s, %s, %s, %s, 'processing', %s, %s) RETURNING {_COLS}",
                    (doc_id, user_id, thread_id, filename[:255], len(data), self.embed_model),
                )
            ).fetchone()
        assert row is not None
        task = asyncio.create_task(self._ingest(doc_id, data), name=f"ingest:{doc_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return Document.from_row(row)

    async def catalog(self, user_id: str | None, thread_id: str | None = None) -> list[Document]:
        sql = f"SELECT {_COLS} FROM documents WHERE {_USER}"
        params: dict[str, Any] = {"uid": user_id}
        if thread_id is not None:
            sql += " AND thread_id = %(tid)s::uuid"
            params["tid"] = thread_id
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(sql + " ORDER BY created_at DESC", params)).fetchall()
        return [Document.from_row(r) for r in rows]

    async def get(self, user_id: str | None, doc_id: str) -> Document | None:
        try:
            uuid.UUID(doc_id)
        except ValueError:
            return None
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {_COLS} FROM documents WHERE id = %(id)s AND {_USER}",
                    {"id": doc_id, "uid": user_id},
                )
            ).fetchone()
        return Document.from_row(row) if row else None

    async def resolve(self, user_id: str | None, ref: str) -> Document | None:
        """A document by id, or by (partial) filename, among the user's ready documents."""
        doc = await self.get(user_id, ref)
        if doc is not None:
            return doc
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    f"SELECT {_COLS} FROM documents WHERE {_USER} AND filename ILIKE %(f)s "
                    "ORDER BY (lower(filename) = lower(%(exact)s)) DESC, created_at DESC LIMIT 1",
                    {"uid": user_id, "f": f"%{ref.strip()}%", "exact": ref.strip()},
                )
            ).fetchone()
        return Document.from_row(row) if row else None

    async def delete(self, user_id: str | None, doc_id: str) -> bool:
        if await self.get(user_id, doc_id) is None:
            return False
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                f"DELETE FROM documents WHERE id = %(id)s AND {_USER}",
                {"id": doc_id, "uid": user_id},
            )
        return cur.rowcount > 0

    async def close_stale(self) -> None:
        """Ingestions interrupted by a restart can't resume (the upload isn't kept)."""
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET status = 'error', error = 'processing was interrupted by a "
                "server restart; please upload it again' WHERE status = 'processing'"
            )

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    # ------------------------------------------------------------------ ingestion
    async def _ingest(self, doc_id: str, data: bytes) -> None:
        try:
            pages = await asyncio.to_thread(extract_pages, data, self.max_pages)
            chunks = chunk_pages(pages)
            if len(chunks) > self.max_chunks:
                raise DocumentError(f"the document is too long ({len(chunks)} chunks)")
            vectors: list[list[float]] = []
            for i in range(0, len(chunks), EMBED_BATCH):
                batch = [c.text for c in chunks[i : i + EMBED_BATCH]]
                vectors += await self.embeddings.aembed_documents(batch)
            async with self.pool.connection() as conn, conn.transaction():
                exists = await (
                    await conn.execute("SELECT 1 FROM documents WHERE id = %s", (doc_id,))
                ).fetchone()
                if not exists:  # deleted while processing
                    return
                async with conn.cursor() as cur:
                    await cur.executemany(
                        "INSERT INTO document_pages (document_id, page, text) VALUES (%s, %s, %s)",
                        [(doc_id, i + 1, t) for i, t in enumerate(pages)],
                    )
                    await cur.executemany(
                        "INSERT INTO document_chunks (document_id, ord, page_start, page_end, "
                        "text, embedding) VALUES (%s, %s, %s, %s, %s, %s::vector)",
                        [
                            (doc_id, c.ord, c.page_start, c.page_end, c.text, _vec(v))
                            for c, v in zip(chunks, vectors, strict=True)
                        ],
                    )
                await conn.execute(
                    "UPDATE documents SET status = 'ready', pages = %s, chunks = %s, "
                    "ready_at = now() WHERE id = %s",
                    (len(pages), len(chunks), doc_id),
                )
            log.info("document_ready", document=doc_id, pages=len(pages), chunks=len(chunks))
        except Exception as exc:
            reason = (
                str(exc)
                if isinstance(exc, DocumentError)
                else f"processing failed ({type(exc).__name__}: {str(exc)[:200]})"
            )
            log.warning("document_failed", document=doc_id, error=reason)
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE documents SET status = 'error', error = %s WHERE id = %s",
                    (reason, doc_id),
                )

    # ------------------------------------------------------------------ retrieval
    async def search(
        self, user_id: str | None, query: str, doc_ids: list[str] | None = None, k: int = 6
    ) -> list[Hit]:
        qvec = _vec(await self.embeddings.aembed_query(query))
        terms = [w.lower() for w in _WORD.findall(query) if len(w) > 1][:30]
        tsquery = " | ".join("'" + t.replace("'", "''") + "'" for t in terms) or "''"
        params = {
            "uid": user_id,
            "q": qvec,
            "ts": tsquery,
            "ids": doc_ids,
            "model": self.embed_model,
            "n": max(k * 4, 20),
            "k": k,
            "rrf": RRF_K,
        }
        scope = (
            "d.status = 'ready' AND d.user_id IS NOT DISTINCT FROM %(uid)s::uuid "
            "AND d.embed_model = %(model)s "
            "AND (%(ids)s::uuid[] IS NULL OR d.id = ANY(%(ids)s::uuid[]))"
        )
        sql = f"""
        WITH v AS (
            SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> %(q)s::vector) AS r
            FROM document_chunks c JOIN documents d ON d.id = c.document_id
            WHERE {scope} ORDER BY c.embedding <=> %(q)s::vector LIMIT %(n)s
        ), t AS (
            SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, query) DESC) AS r
            FROM document_chunks c JOIN documents d ON d.id = c.document_id,
                 to_tsquery('english', %(ts)s) query
            WHERE {scope} AND c.tsv @@ query
            ORDER BY ts_rank_cd(c.tsv, query) DESC LIMIT %(n)s
        ), fused AS (
            SELECT coalesce(v.id, t.id) AS id,
                   coalesce(1.0 / (%(rrf)s + v.r), 0) + coalesce(1.0 / (%(rrf)s + t.r), 0) AS score
            FROM v FULL OUTER JOIN t ON v.id = t.id
        )
        SELECT c.document_id, d.filename, c.page_start, c.page_end, c.text, f.score
        FROM fused f JOIN document_chunks c ON c.id = f.id JOIN documents d ON d.id = c.document_id
        ORDER BY f.score DESC LIMIT %(k)s
        """
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(sql, params)).fetchall()
        return [
            Hit(
                str(r["document_id"]),
                r["filename"],
                r["page_start"],
                r["page_end"],
                r["text"],
                float(r["score"]),
            )
            for r in rows
        ]

    async def read_pages(
        self, user_id: str | None, doc_id: str, start: int, end: int
    ) -> list[tuple[int, str]]:
        if await self.get(user_id, doc_id) is None:
            return []
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT page, text FROM document_pages WHERE document_id = %s "
                    "AND page BETWEEN %s AND %s ORDER BY page",
                    (doc_id, start, end),
                )
            ).fetchall()
        return [(r["page"], r["text"]) for r in rows]


def _vec(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"
