"""fetch_url: web pages, online PDFs, and clear answers for what it can't read."""

from __future__ import annotations

import httpx
import pytest
import respx
from fpdf import FPDF
from nexus_core import fetch
from nexus_core.fetch import FetchError, fetch_markdown


def make_pdf(pages: list[str], title: str = "") -> bytes:
    pdf = FPDF()
    if title:
        pdf.set_title(title)
    pdf.set_font("Helvetica", size=12)
    for text in pages:
        pdf.add_page()
        if text:
            pdf.cell(text=text)
    return bytes(pdf.output())


@pytest.fixture(autouse=True)
def _public(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ok(url: str) -> None:
        return None

    monkeypatch.setattr(fetch, "assert_public_url", ok)


@respx.mock
async def test_reads_an_online_pdf_page_by_page() -> None:
    data = make_pdf(["Quarterly revenue grew 12 percent.", "Outlook: steady."], "Q3 report")
    respx.get("https://example.org/r.pdf").respond(
        200, content=data, headers={"content-type": "application/pdf"}
    )
    out = await fetch_markdown("https://example.org/r.pdf")
    assert out["title"] == "Q3 report"
    text = str(out["content"])
    assert "## Page 1" in text and "Quarterly revenue grew 12 percent." in text
    assert "## Page 2" in text and "Outlook: steady." in text


@respx.mock
async def test_a_pdf_sent_as_binary_is_recognized_by_its_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fetch, "MAX_BYTES", 100)  # larger than a page's allowance
    data = make_pdf(["Hello from a PDF."])
    respx.get("https://example.org/dl").respond(
        200, content=data, headers={"content-type": "application/octet-stream"}
    )
    out = await fetch_markdown("https://example.org/dl")
    assert "Hello from a PDF." in str(out["content"])


@respx.mock
async def test_a_pdf_without_text_says_to_attach_it() -> None:
    respx.get("https://example.org/scan.pdf").respond(
        200, content=make_pdf([""]), headers={"content-type": "application/pdf"}
    )
    with pytest.raises(FetchError, match="attach it in the chat"):
        await fetch_markdown("https://example.org/scan.pdf")


@respx.mock
async def test_too_large_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "MAX_BYTES", 100)
    monkeypatch.setattr(fetch, "MAX_PDF_BYTES", 200)
    respx.get("https://example.org/big.pdf").respond(
        200, content=b"%PDF-1.7\n" + b"x" * 5000, headers={"content-type": "application/pdf"}
    )
    with pytest.raises(FetchError, match="larger than"):
        await fetch_markdown("https://example.org/big.pdf")


@respx.mock
async def test_other_files_get_an_answer_that_names_no_missing_tool() -> None:
    respx.get("https://example.org/a.zip").respond(
        200, content=b"PK\x03\x04", headers={"content-type": "application/zip"}
    )
    with pytest.raises(FetchError) as err:
        await fetch_markdown("https://example.org/a.zip")
    assert "attach it in the chat" in str(err.value)
    assert "extract_document" not in str(err.value)


@respx.mock
async def test_pages_still_page() -> None:
    respx.get("https://example.org/").mock(
        return_value=httpx.Response(
            200,
            text="<html><title>T</title><main>" + "word " * 400 + "</main></html>",
            headers={"content-type": "text/html"},
        )
    )
    first = await fetch_markdown("https://example.org/", max_chars=600)
    assert first["title"] == "T" and first["next_start"] == 600
    rest = await fetch_markdown("https://example.org/", max_chars=600, start=1800)
    assert rest["next_start"] is None
