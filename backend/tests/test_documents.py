"""Upload (PDF, picture, Office) -> extraction -> chunks + embeddings -> hybrid search ->
agent tools."""

from __future__ import annotations

import asyncio
import hashlib
import io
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
from nexus.documents.ocr import OCR
from nexus.documents.pdf import DocumentError, chunk_pages, extract_pages
from nexus.mcp.hub import MCPHub
from nexus.runtime import Runtime, open_runtime
from pdfgen import make_pdf
from test_api import login, sse


class FakeVision:
    """Stands in for the vision model: a fixed description; answers name the question."""

    model_id = "fake:vision"

    def __init__(self) -> None:
        self.asked: list[tuple[bytes, str]] = []

    async def describe(self, jpeg: bytes) -> str:
        return "A printed cafe receipt photographed on a wooden table, with a red stamp."

    async def ask(self, jpeg: bytes, question: str) -> str:
        self.asked.append((jpeg, question))
        return "The stamp is red and round."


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
    with pytest.raises(DocumentError, match=r"scanned.*OCR"):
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
        docs = DocumentLibrary(
            lib.pool,
            HashEmbeddings(),
            "hash-test",
            ocr=OCR(),
            vision=FakeVision(),  # type: ignore[arg-type]
        )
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
        "/documents", headers=h, files={"file": (name, data, "application/octet-stream")}, data=form
    )
    assert r.status_code == 202, r.text
    doc = r.json()
    for _ in range(200):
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
        assert "report.pdf (PDF, 3 pages)" in context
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
        # The PDF is kept as uploaded, to open in the browser, and its text page by page.
        f = await client.get(f"/documents/{doc['id']}/file", headers=h)
        assert f.status_code == 200 and f.content == REPORT
        assert f.headers["content-type"] == "application/pdf"
        assert f.headers["content-disposition"].startswith("inline;")
        text = (await client.get(f"/documents/{doc['id']}/text", headers=h)).json()
        assert len(text["pages"]) == 3 and "48 million" in text["pages"][1]
        bad = await client.post(
            "/documents",
            headers=h,
            files={"file": ("x.pdf", bytes(range(256)) * 4, "application/pdf")},
        )
        assert bad.status_code == 415
        broken = await upload(client, h, make_pdf([[]]), "scan.pdf", None)
        assert broken["status"] == "error" and "even with text recognition" in broken["error"]

        pool = create_pool(test_settings.database_url)
        await pool.open()
        email = f"d{uuid.uuid4().hex[:8]}@test.local"
        await create_user(pool, email, "another long password")
        await pool.close()
        other = await login(client, email, "another long password")
        assert (await client.get(f"/documents/{doc['id']}", headers=other)).status_code == 404
        for part in ("file", "text"):
            r = await client.get(f"/documents/{doc['id']}/{part}", headers=other)
            assert r.status_code == 404
        assert (await client.delete(f"/documents/{doc['id']}", headers=other)).status_code == 404
        assert (await client.get("/documents", headers=other)).json() == []

        # The search tool, called as the other user, finds nothing of the first user's.
        from nexus.mcp.local import ToolContext, tool_context

        rt = client._transport.app.state.runtime  # type: ignore[attr-defined]
        me = (await client.get("/auth/me", headers=other)).json()
        tool_context.set(ToolContext(me["id"], None))
        r = await rt.hub.call_tool("documents__search", {"query": "warranty"})
        assert "no passages found" in r.content[0].text.lower()
        admin = (await client.get("/auth/me", headers=h)).json()
        tool_context.set(ToolContext(admin["id"], None))
        r = await rt.hub.call_tool(
            "documents__read_pages", {"document": "private", "start_page": 2}
        )
        assert "48 million" in r.content[0].text and "private.pdf, p. 3" in r.content[0].text

        assert (await client.delete(f"/documents/{doc['id']}", headers=h)).status_code == 204
        assert (await client.get(f"/documents/{doc['id']}", headers=h)).status_code == 404


@pytest.mark.integration
async def test_chat_about_an_uploaded_picture(test_settings: Settings) -> None:
    from test_formats import RECEIPT, encoded, picture

    script = [
        # gives up on the summary first: nudged to look at the picture itself
        AIMessage("The description does not mention the colour of the stamp."),
        AIMessage(
            "",
            tool_calls=[
                call("documents__ask_image", {"question": "What colour is the stamp?"}, "c1")
            ],
        ),
        AIMessage("The stamp is red [receipt.png]."),
    ]
    async with app_with(test_settings, script) as (client, model):
        h = await login(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        doc = await upload(client, h, encoded(picture(RECEIPT), "PNG"), "receipt.png", t["id"])
        assert doc["status"] == "ready", doc
        assert (doc["kind"], doc["unit"], doc["pages"]) == ("image", "image", 1)
        img = await client.get(f"/documents/{doc['id']}/image", headers=h)
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        assert img.content[:3] == b"\xff\xd8\xff"

        events = sse(
            (
                await client.post(
                    f"/threads/{t['id']}/messages",
                    json={"content": "What colour is the stamp on it?"},
                    headers=h,
                )
            ).text
        )
        assert events[-1]["status"] == "completed"
        # the picture's description and its text reach the model with the message, even
        # though the question shares no words with them
        sent = model.seen[0]
        user_at = next(i for i, m in enumerate(sent) if "stamp on it" in str(m.content))
        context = str(sent[user_at + 1].content)
        assert "receipt.png (picture)" in context and "[receipt.png]" in context
        assert "wooden table" in context and "400.50" in context  # description + OCR
        assert "documents__ask_image" in context
        # the agent asked the vision model, which looked at the kept picture
        result = next(e for e in events if e["type"] == "tool_result")
        assert result["status"] == "success"
        nudged = model.seen[1]
        assert "documents__ask_image" in str(nudged[-1].content)
        assert not any("does not mention" in str(m.content) for m in nudged)  # dropped
        tool_msg = next(m for m in model.seen[2] if isinstance(m, ToolMessage))
        assert "red and round" in str(tool_msg.content) and "[receipt.png]" in str(tool_msg.content)
        rt = client._transport.app.state.runtime  # type: ignore[attr-defined]
        asked = rt.documents.vision.asked
        assert asked == [(img.content, "What colour is the stamp?")]

        # Office files and text are accepted too; unknown binaries are refused with the list
        from pptx import Presentation

        deck = Presentation()
        deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = "Roadmap 2027"
        out = io.BytesIO()
        deck.save(out)
        slides = await upload(client, h, out.getvalue(), "deck.pptx", None)
        assert (slides["status"], slides["kind"], slides["unit"]) == ("ready", "pptx", "slide")
        bad = await client.post(
            "/documents", headers=h, files={"file": ("x.bin", bytes(range(256)) * 4, "x/y")}
        )
        assert bad.status_code == 415 and "Supported: PDF, pictures" in bad.json()["detail"]
        # a picture with nothing to read and no description is explained, not stored empty
        rt.documents.vision = None
        blank = await upload(
            client, h, encoded(picture([], size=(200, 200)), "PNG"), "blank.png", None
        )
        assert blank["status"] == "error" and "no vision model" in blank["error"]
