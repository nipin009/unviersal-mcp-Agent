"""PDF text extraction and chunking (pure Python: pypdf)."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PdfReadError


class DocumentError(ValueError):
    """The file can't be used; the message is shown to the user."""


@dataclass
class Chunk:
    ord: int
    page_start: int
    page_end: int
    text: str


def extract_pages(data: bytes, max_pages: int) -> list[str]:
    """Text of each page (1-based order). Raises DocumentError for unusable files, including
    image-only PDFs (`formats.extract` reads those with OCR)."""
    pages = page_texts(data, max_pages)
    if sum(len(p) for p in pages) < 20:
        raise DocumentError(
            "no text could be extracted: it looks like a scanned/image-only PDF and text "
            "recognition (OCR) is turned off"
        )
    return pages


def page_texts(data: bytes, max_pages: int) -> list[str]:
    """Embedded text of each page; empty for pages that are only a picture."""
    if not data.startswith(b"%PDF-"):
        raise DocumentError("not a PDF file")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentError("the PDF is password-protected")
        n = len(reader.pages)
        if n > max_pages:
            raise DocumentError(f"the PDF has {n} pages; the limit is {max_pages}")
        pages = [_clean(p.extract_text() or "") for p in reader.pages]
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise DocumentError(f"could not read the PDF ({type(exc).__name__})") from exc
    return pages


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r", "\n")
    text = re.sub(r"-\n(?=[a-z])", "", text)  # re-join hyphenated line breaks
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _paragraphs(page: str, limit: int) -> list[str]:
    """Paragraphs of a page; over-long ones are split at sentence/line boundaries."""
    out: list[str] = []
    for para in re.split(r"\n\s*\n", page):
        para = para.strip()
        while len(para) > limit:
            cut = max(para.rfind(". ", 0, limit), para.rfind("\n", 0, limit))
            cut = cut + 1 if cut > limit // 3 else limit
            out.append(para[:cut].strip())
            para = para[cut:].strip()
        if para:
            out.append(para)
    return out


def chunk_pages(pages: list[str], target: int = 1000, overlap: int = 200) -> list[Chunk]:
    """~`target`-char chunks of whole paragraphs within one page (so each passage cites one
    page); consecutive chunks of a page share up to `overlap` chars, so a fact at a chunk
    boundary is found from either side."""
    paras = [(i + 1, p) for i, page in enumerate(pages) for p in _paragraphs(page, target)]
    chunks: list[Chunk] = []
    cur: list[tuple[int, str]] = []
    size = 0
    for page_no, para in paras:
        if cur and cur[-1][0] != page_no:  # never span pages: citations stay exact
            chunks.append(_make(len(chunks), cur))
            cur, size = [], 0
        if cur and size + len(para) > target:
            chunks.append(_make(len(chunks), cur))
            tail: list[tuple[int, str]] = []
            kept = 0
            for item in reversed(cur):
                if kept + len(item[1]) > overlap:
                    break
                tail.insert(0, item)
                kept += len(item[1])
            cur, size = tail, kept
        cur.append((page_no, para))
        size += len(para)
    if cur:
        chunks.append(_make(len(chunks), cur))
    return chunks


def _make(ord_: int, items: list[tuple[int, str]]) -> Chunk:
    return Chunk(ord_, items[0][0], items[-1][0], "\n\n".join(t for _, t in items))
