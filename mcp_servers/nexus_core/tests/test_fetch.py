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


IP = "93.184.215.14"  # every test host "resolves" here (requests go to the checked IP)
DNS: dict[str, list[str]] = {}


@pytest.fixture(autouse=True)
def _dns(monkeypatch: pytest.MonkeyPatch) -> None:
    DNS.clear()

    async def lookup(host: str) -> list[str]:
        return DNS.get(host, [IP])

    monkeypatch.setattr(fetch, "_lookup", lookup)


@respx.mock
async def test_reads_an_online_pdf_page_by_page() -> None:
    data = make_pdf(["Quarterly revenue grew 12 percent.", "Outlook: steady."], "Q3 report")
    respx.get(f"https://{IP}/r.pdf").respond(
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
    respx.get(f"https://{IP}/dl").respond(
        200, content=data, headers={"content-type": "application/octet-stream"}
    )
    out = await fetch_markdown("https://example.org/dl")
    assert "Hello from a PDF." in str(out["content"])


@respx.mock
async def test_a_pdf_without_text_says_to_attach_it() -> None:
    respx.get(f"https://{IP}/scan.pdf").respond(
        200, content=make_pdf([""]), headers={"content-type": "application/pdf"}
    )
    with pytest.raises(FetchError, match="attach it in the chat"):
        await fetch_markdown("https://example.org/scan.pdf")


@respx.mock
async def test_too_large_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "MAX_BYTES", 100)
    monkeypatch.setattr(fetch, "MAX_PDF_BYTES", 200)
    respx.get(f"https://{IP}/big.pdf").respond(
        200, content=b"%PDF-1.7\n" + b"x" * 5000, headers={"content-type": "application/pdf"}
    )
    with pytest.raises(FetchError, match="larger than"):
        await fetch_markdown("https://example.org/big.pdf")


@respx.mock
async def test_other_files_get_an_answer_that_names_no_missing_tool() -> None:
    respx.get(f"https://{IP}/a.zip").respond(
        200, content=b"PK\x03\x04", headers={"content-type": "application/zip"}
    )
    with pytest.raises(FetchError) as err:
        await fetch_markdown("https://example.org/a.zip")
    assert "attach it in the chat" in str(err.value)
    assert "extract_document" not in str(err.value)


@respx.mock
async def test_pages_still_page() -> None:
    respx.get(f"https://{IP}/").mock(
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


@respx.mock
async def test_requests_go_to_the_checked_address_with_the_real_host_name() -> None:
    route = respx.get(f"https://{IP}/page").respond(
        200, text="hi", headers={"content-type": "text/plain"}
    )
    out = await fetch_markdown("https://example.org/page")
    assert out["url"] == "https://example.org/page" and out["content"] == "hi"
    req = route.calls.last.request
    assert req.headers["host"] == "example.org"
    assert req.extensions["sni_hostname"] == "example.org"  # TLS checks the real name


async def test_a_host_with_any_internal_address_is_refused() -> None:
    DNS["mixed.example"] = [IP, "10.0.0.7"]
    with pytest.raises(FetchError, match="non-public"):
        await fetch_markdown("https://mixed.example/")


@respx.mock
async def test_a_redirect_to_an_internal_host_is_refused() -> None:
    DNS["internal.example"] = ["127.0.0.1"]
    respx.get(f"https://{IP}/go").respond(302, headers={"location": "http://internal.example/x"})
    with pytest.raises(FetchError, match="non-public"):
        await fetch_markdown("https://example.org/go")


def test_pinned_request_keeps_ports_and_brackets_ipv6() -> None:
    from urllib.parse import urlparse

    target, host, ext = fetch.pinned_request(
        urlparse("http://example.org:8080/a?b=1"), "2606:4700::1"
    )
    assert target == "http://[2606:4700::1]:8080/a?b=1"
    assert host == {"Host": "example.org:8080"} and ext == {}
