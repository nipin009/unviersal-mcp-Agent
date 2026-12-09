"""Fetch a public web page (or an online PDF) and return readable text, with SSRF protection."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from markdownify import markdownify

MAX_BYTES = 3_000_000
MAX_PDF_BYTES = 25_000_000  # a truncated PDF can't be read, so PDFs get a larger allowance
MAX_PDF_PAGES = 200
MAX_REDIRECTS = 5
USER_AGENT = "NexusAgent/0.1 (+https://github.com/; MCP fetch tool)"
_STRIP = [
    "script",
    "style",
    "noscript",
    "iframe",
    "svg",
    "form",
    "nav",
    "footer",
    "header",
    "aside",
]


class FetchError(Exception):
    pass


def _is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast


async def assert_public_url(url: str) -> None:
    """Reject non-http(s) schemes and hosts that resolve to private/internal addresses."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise FetchError(f"only http/https URLs are allowed, got {parsed.scheme!r}")
    host = parsed.hostname
    if not host:
        raise FetchError("URL has no host")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"cannot resolve host {host!r}") from exc
    for info in infos:
        ip = str(info[4][0])
        if not _is_public_ip(ip):
            raise FetchError(f"refusing to fetch non-public address {ip} for host {host!r}")


def html_to_markdown(html: str, base_url: str | None = None) -> tuple[str, str]:
    """Return (title, markdown) for an HTML document, dropping chrome and scripts."""
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    for tag in soup(_STRIP):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    if base_url:
        for a in root.find_all("a", href=True):
            a["href"] = urljoin(base_url, str(a["href"]))
    md = markdownify(str(root), heading_style="ATX", strip=["img"])
    lines = [ln.rstrip() for ln in md.splitlines()]
    text = "\n".join(lines)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return title, text.strip()


def _is_pdf(ctype: str, head: bytes) -> bool:
    return "application/pdf" in ctype or head.lstrip()[:5] == b"%PDF-"


def pdf_to_text(data: bytes) -> tuple[str, str]:
    """Return (title, text) of a PDF's text layer, with a heading per page."""
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise FetchError(f"could not read the PDF ({exc})") from exc
    try:
        title = str(pdf.get_metadata_dict().get("Title") or "").strip()
        total = len(pdf)
        pages = []
        for i in range(min(total, MAX_PDF_PAGES)):
            page = pdf[i]
            try:
                text = page.get_textpage().get_text_range().replace("\r\n", "\n").strip()
            finally:
                page.close()
            if text:
                pages.append(f"## Page {i + 1}\n\n{text}")
    finally:
        pdf.close()
    if not pages:
        raise FetchError(
            "this PDF has no text layer (probably scanned); ask the user to download it and "
            "attach it in the chat, where it is read with OCR"
        )
    if total > MAX_PDF_PAGES:
        pages.append(f"(Only the first {MAX_PDF_PAGES} of {total} pages were read.)")
    return title, "\n\n".join(pages)


async def fetch_markdown(url: str, max_chars: int = 20_000, start: int = 0) -> dict[str, object]:
    current = url
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0), follow_redirects=False, headers={"User-Agent": USER_AGENT}
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await assert_public_url(current)  # re-checked on every hop
            async with client.stream("GET", current) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise FetchError("redirect without location")
                    current = urljoin(current, location)
                    continue
                if resp.status_code >= 400:
                    raise FetchError(f"HTTP {resp.status_code} for {current}")
                ctype = resp.headers.get("content-type", "").lower()
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) <= MAX_BYTES:
                        continue
                    if not _is_pdf(ctype, bytes(body[:1024])):
                        break  # a page: the first MAX_BYTES are plenty
                    if len(body) > MAX_PDF_BYTES:  # a cut-off PDF can't be read
                        raise FetchError(f"the PDF is larger than {MAX_PDF_BYTES // 1_000_000} MB")
                encoding = resp.encoding or "utf-8"
            break
        else:
            raise FetchError("too many redirects")

    if _is_pdf(ctype, bytes(body[:1024])):
        title, content = pdf_to_text(bytes(body))
        return _page(current, title, content, max_chars, start)
    text = body.decode(encoding, errors="replace")
    if "html" in ctype or text.lstrip().lower().startswith(("<!doctype html", "<html")):
        title, content = html_to_markdown(text, current)
    elif ctype.startswith(("text/", "application/json", "application/xml")):
        title, content = "", text
    else:
        raise FetchError(
            f"cannot read content type {ctype!r}: this tool reads web pages, text and PDFs. "
            "For other files, ask the user to download the file and attach it in the chat"
        )
    return _page(current, title, content, max_chars, start)


def _page(url: str, title: str, content: str, max_chars: int, start: int) -> dict[str, object]:

    page = content[start : start + max_chars]
    next_start = start + max_chars if start + max_chars < len(content) else None
    return {
        "url": url,
        "title": title,
        "content": page,
        "total_chars": len(content),
        "next_start": next_start,
    }
