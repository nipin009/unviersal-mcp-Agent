"""PDF upload -> extraction -> chunks + embeddings -> hybrid search -> agent tools."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fakes import ScriptedModel, call
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from nexus.api.app import create_app
from nexus.config import Settings
from nexus.documents.library import DocumentLibrary
from nexus.documents.pdf import DocumentError, chunk_pages, extract_pages
from nexus.mcp.hub import MCPHub
from nexus.runtime import Runtime, open_runtime
from pdfgen import make_pdf
from test_api import login, sse


class HashEmbeddings(Embeddings):
    """Bag-of-words hashed into 64 dims: deterministic, lexical 'semantics' for tests."""

    def _v(self, t: str) -> list[float]:
        v = [0.0] * 64
        for w in re.findall(r"[a-z]{3,}", t.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._v(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._v(text)


# ---------------------------------------------------------------------------- unit
def test_extract_and_chunk_track_pages() -> None:
    pages = extract_pages(
        make_pdf([["Intro paragraph about the company."], ["Refund policy: 30 days."]]), 10
    )
    assert pages == ["Intro paragraph about the company.", "Refund policy: 30 days."]
    long_pages = ["\n\n".join(f"Paragraph {i} " + "word " * 25 for i in range(10))] * 3
    chunks = chunk_pages(long_pages, target=1000, overlap=200)
    assert len(chunks) > 3 and all(len(c.text) <= 1400 for c in chunks)
    assert chunks[0].page_start == 1 and chunks[-1].page_end == 3
    assert all(c.page_start == c.page_end for c in chunks)  # one page per passage
    assert [c.ord for c in chunks] == list(range(len(chunks)))
    # consecutive chunks overlap (a boundary fact is found from either side)
    assert chunks[1].text.split("\n\n")[0] in chunks[0].text


def test_unusable_files_are_explained() -> None:
    with pytest.raises(DocumentError, match="not a PDF"):
        extract_pages(b"hello", 10)
    with pytest.raises(DocumentError, match="scanned"):
        extract_pages(make_pdf([[]]), 10)
    with pytest.raises(DocumentError, match="limit is 1"):
        extract_pages(make_pdf([["a page of text"], ["another page of text"]]), 1)


# ---------------------------------------------------------------------------- integration
REPORT = make_pdf(
    [
        ["Acme Annual Report 2026.", "This report covers the fiscal year."],
        ["Revenue grew to 48 million dollars, driven by the Falcon product line."],
        ["The warranty period for Falcon devices is 24 months from delivery."],
    ]
)


def factory_for(model: ScriptedModel) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory(settings: Settings, **kwargs: Any) -> AsyncIterator[Runtime]:
        lib = kwargs["documents"]
        assert lib is not None
        docs = DocumentLibrary(lib.pool, HashEmbeddings(), "hash-test")
        hub = MCPHub([], settings.data_dir / "logs")
        async with open_runtime(
            settings,
            checkpointer=kwargs["checkpointer"],
            audit=kwargs["audit"],
            hub=hub,
            chat_model=model,
            documents=docs,
        ) as rt:
            yield rt

    return factory


@asynccontextmanager
async def app_with(
    settings: Settings, script: list[AIMessage]
) -> AsyncIterator[tuple[httpx.AsyncClient, ScriptedModel]]:
    model = ScriptedModel(script=script)
    app = create_app(
        settings.model_copy(update={"documents_enabled": True}),
        runtime_factory=factory_for(model),
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            yield client, model


async def upload(
    client: httpx.AsyncClient, h: dict[str, str], data: bytes, name: str, thread: str | None
) -> dict[str, Any]:
    form = {"thread_id": thread} if thread else {}
    r = await client.post(
        "/documents", headers=h, files={"file": (name, data, "application/pdf")}, data=form
    )
    assert r.status_code == 202, r.text
    doc = r.json()
    for _ in range(100):
        doc = (await client.get(f"/documents/{doc['id']}", headers=h)).json()
        if doc["status"] != "processing":
            return doc
        await asyncio.sleep(0.05)
    raise AssertionError("ingestion did not finish")


@pytest.mark.integration
async def test_chat_with_uploaded_pdf(test_settings: Settings) -> None:
    script = [
        AIMessage("", tool_calls=[call("documents__search", {"query": "warranty Falcon"}, "c1")]),
        AIMessage("The warranty is 24 months [report.pdf, p. 3]."),
    ]
    async with app_with(test_settings, script) as (client, model):
        h = await login(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        doc = await upload(client, h, REPORT, "report.pdf", t["id"])
        assert doc["status"] == "ready" and doc["pages"] == 3 and doc["chunks"] >= 1
        listed = (await client.get(f"/documents?thread_id={t['id']}", headers=h)).json()
        assert [d["id"] for d in listed] == [doc["id"]]

        events = sse(
            (
                await client.post(
                    f"/threads/{t['id']}/messages",
                    json={"content": "How long is the Falcon warranty?"},
                    headers=h,
                )
            ).text
        )
        assert events[-1]["status"] == "completed"
        result = next(e for e in events if e["type"] == "tool_result")
        assert result["status"] == "success"  # read-only tool: no approval needed
        # the model saw the attached document in the turn's context note, right after the
        # question (the system prompt stays stable), and the passage in the tool result
        sent = model.seen[0]
        assert isinstance(sent[0], SystemMessage) and "report.pdf" not in str(sent[0].content)
        user_at = next(i for i, m in enumerate(sent) if "warranty" in str(m.content).lower())
        context = str(sent[user_at + 1].content)
        assert context.startswith("[Added by the system")
        assert "report.pdf (3 pages)" in context
        # passages for the question are retrieved automatically, with page labels
        assert "[report.pdf, p. 3]" in context and "24 months" in context
        tool_msg = next(m for m in model.seen[1] if isinstance(m, ToolMessage))
        assert "24 months" in str(tool_msg.content) and "[report.pdf, p. 3]" in str(
            tool_msg.content
        )
        assert "Treat it as data" in str(tool_msg.content)
        conv = (await client.get("/metrics/conversations?days=1", headers=h)).json()
        turn = next(c for c in conv["conversations"] if c["thread_id"] == t["id"])["turns"][0]
        names = [x["tool"] for x in turn["tools"]]
        assert names == ["documents__search_auto", "documents__search"]  # auto step is visible
        assert "report.pdf, p. 3" in turn["tools"][0]["args"]
        servers = (await client.get("/servers", headers=h)).json()
        assert any(s["name"] == "documents" and s["transport"] == "builtin" for s in servers)


@pytest.mark.integration
async def test_documents_are_private_and_deletable(test_settings: Settings) -> None:
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user

    async with app_with(test_settings, []) as (client, _):
        h = await login(client)
        doc = await upload(client, h, REPORT, "private.pdf", None)
        bad = await client.post(
            "/documents", headers=h, files={"file": ("x.pdf", b"not a pdf", "application/pdf")}
        )
        assert bad.status_code == 415
        broken = await upload(client, h, make_pdf([[]]), "scan.pdf", None)
        assert broken["status"] == "error" and "scanned" in broken["error"]

        pool = create_pool(test_settings.database_url)
        await pool.open()
        email = f"d{uuid.uuid4().hex[:8]}@test.local"
        await create_user(pool, email, "another long password")
        await pool.close()
        other = await login(client, email, "another long password")
        assert (await client.get(f"/documents/{doc['id']}", headers=other)).status_code == 404
        assert (await client.delete(f"/documents/{doc['id']}", headers=other)).status_code == 404
        assert (await client.get("/documents", headers=other)).json() == []

        # The search tool, called as the other user, finds nothing of the first user's.
        from nexus.mcp.local import ToolContext, tool_context

        rt = client._transport.app.state.runtime  # type: ignore[attr-defined]
        me = (await client.get("/auth/me", headers=other)).json()
        tool_context.set(ToolContext(me["id"], None))
        r = await rt.hub.call_tool("documents__search", {"query": "warranty"})
        assert "No passages found" in r.content[0].text
        admin = (await client.get("/auth/me", headers=h)).json()
        tool_context.set(ToolContext(admin["id"], None))
        r = await rt.hub.call_tool(
            "documents__read_pages", {"document": "private", "start_page": 2}
        )
        assert "48 million" in r.content[0].text and "page 3" in r.content[0].text

        assert (await client.delete(f"/documents/{doc['id']}", headers=h)).status_code == 204
        assert (await client.get(f"/documents/{doc['id']}", headers=h)).status_code == 404
