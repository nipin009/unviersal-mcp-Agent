"""What an upload is, and its text.

PDFs (scanned pages go through OCR), pictures (OCR here; the vision model's description is
added by the library), Word, PowerPoint, Excel, and text files (plain text, Markdown, CSV,
JSON, HTML, code...). Each file becomes a list of parts in its own unit: PDF pages, slides,
sheets, or ~4000-character parts of a text, so answers can cite "deck.pptx, slide 4".
"""

from __future__ import annotations

import html.parser
import io
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from PIL import Image, ImageOps, UnidentifiedImageError

from nexus.documents.pdf import DocumentError, _clean, page_texts

SUPPORTED = (
    "PDF, pictures (JPEG, PNG, WebP, HEIC, GIF, BMP, TIFF), Word (.docx), PowerPoint (.pptx), "
    "Excel (.xlsx) and text files (.txt, .md, .csv, .json, .html, code ...)"
)
IMAGE_MAX_PIXELS = 80_000_000  # ~ a 10000 x 8000 photo; bigger is refused (decompression bombs)
KEEP_SIDE = 2048  # pictures are kept (for later questions) at most this large
PART_CHARS = 4000  # text without pages is split into parts of about this size
SHEET_MAX_ROWS = 5000
_OLD_OFFICE = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx"}
_HEIF_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif")

Image.MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS

try:  # HEIC/HEIF photos from phones
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover - optional at runtime
    pass

OCRFunc = Callable[[Image.Image], str]


@dataclass
class Extracted:
    kind: str  # pdf | image | docx | pptx | xlsx | text
    unit: str  # page | slide | sheet | part | image
    pages: list[str]
    image: bytes | None = None  # the picture as a normalized JPEG (kind image)
    notes: list[str] = field(default_factory=list)  # shown to the user, e.g. OCR'd pages


def detect(filename: str, data: bytes) -> str:
    """The kind of an upload, from its content (the name only helps tell text formats apart).
    Raises DocumentError, with what is supported, for anything else."""
    ext = Path(filename).suffix.lower()
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist())
        except zipfile.BadZipFile as exc:
            raise DocumentError("the file is damaged (a broken zip archive)") from exc
        if "word/document.xml" in names:
            return "docx"
        if any(n.startswith("ppt/slides/") for n in names):
            return "pptx"
        if "xl/workbook.xml" in names:
            return "xlsx"
        raise DocumentError(f"this kind of file isn't supported. Supported: {SUPPORTED}")
    if _is_image(data):
        return "image"
    if ext in _OLD_OFFICE:
        raise DocumentError(
            f"old {ext} files aren't supported: save it as {_OLD_OFFICE[ext]} and upload that"
        )
    if _decode(data) is not None:
        return "text"
    raise DocumentError(f"this kind of file isn't supported. Supported: {SUPPORTED}")


def extract(
    filename: str,
    data: bytes,
    *,
    max_pages: int,
    ocr: OCRFunc | None = None,
    ocr_max_pages: int = 100,
) -> Extracted:
    """The text of an upload, part by part. Raises DocumentError for unusable files."""
    kind = detect(filename, data)
    if kind == "pdf":
        return _pdf(data, max_pages, ocr, ocr_max_pages)
    if kind == "image":
        return _image(data, ocr)
    if kind == "docx":
        return _docx(data)
    if kind == "pptx":
        return _pptx(data, max_pages)
    if kind == "xlsx":
        return _xlsx(data, max_pages)
    return _text(filename, data, max_pages)


# --------------------------------------------------------------------------- PDF
def _pdf(data: bytes, max_pages: int, ocr: OCRFunc | None, ocr_max_pages: int) -> Extracted:
    pages = page_texts(data, max_pages)
    notes: list[str] = []
    blank = [i for i, p in enumerate(pages) if len(p) < 30]
    if blank and ocr is not None:
        import pypdfium2 as pdfium

        todo, skipped = blank[:ocr_max_pages], blank[ocr_max_pages:]
        doc = pdfium.PdfDocument(data)
        try:
            for i in todo:
                picture = doc[i].render(scale=2).to_pil()  # ~144 dpi
                text = _clean(ocr(picture))
                if len(text) > len(pages[i]):
                    pages[i] = text
        finally:
            doc.close()
        read = [i + 1 for i in todo if pages[i]]
        if read:
            notes.append(f"text recognized (OCR) on {_pages_list(read)}")
        if skipped:
            notes.append(f"{len(skipped)} more scanned pages were not read (OCR limit)")
    if sum(len(p) for p in pages) < 20:
        raise DocumentError(
            "no text could be found in the PDF, even with text recognition"
            if ocr is not None
            else "no text could be extracted: it looks like a scanned/image-only PDF and text "
            "recognition (OCR) is turned off"
        )
    return Extracted("pdf", "page", pages, notes=notes)


def _pages_list(nums: list[int]) -> str:
    if len(nums) == 1:
        return f"page {nums[0]}"
    if nums == list(range(nums[0], nums[-1] + 1)):
        return f"pages {nums[0]}-{nums[-1]}"
    return "pages " + ", ".join(map(str, nums[:12])) + (" ..." if len(nums) > 12 else "")


# --------------------------------------------------------------------------- pictures
def _is_image(data: bytes) -> bool:
    return (
        data[:3] == b"\xff\xd8\xff"  # JPEG
        or data[:8] == b"\x89PNG\r\n\x1a\n"
        or data[:6] in (b"GIF87a", b"GIF89a")
        or data[:2] == b"BM"
        or data[:4] in (b"II*\x00", b"MM\x00*")  # TIFF
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or (data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS)
    )


def load_image(data: bytes) -> Image.Image:
    """The picture upright (EXIF orientation applied), first frame, RGB on white."""
    try:
        img: Image.Image = Image.open(io.BytesIO(data))
        if img.width * img.height > IMAGE_MAX_PIXELS:
            raise DocumentError(f"the picture is too large ({img.width} x {img.height} pixels)")
        img.load()
    except DocumentError:
        raise
    except Image.DecompressionBombError as exc:
        raise DocumentError("the picture is too large") from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise DocumentError(f"the picture can't be opened ({type(exc).__name__})") from exc
    img = ImageOps.exif_transpose(img) or img
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, "white")
        canvas.paste(rgba, mask=rgba.getchannel("A"))
        return canvas
    return img.convert("RGB")


def _image(data: bytes, ocr: OCRFunc | None) -> Extracted:
    img = load_image(data)
    text = _clean(ocr(img)) if ocr is not None else ""
    kept = img.copy()
    kept.thumbnail((KEEP_SIDE, KEEP_SIDE))
    out = io.BytesIO()
    kept.save(out, "JPEG", quality=88)
    return Extracted("image", "image", [text], image=out.getvalue())


def image_text(description: str | None, ocr_text: str) -> str:
    """The searchable text of a picture: the vision model's description and the OCR text."""
    parts = []
    if description:
        parts.append(f"Description of the picture:\n{description.strip()}")
    if ocr_text.strip():
        parts.append(f"Text found in the picture (OCR):\n{ocr_text.strip()}")
    return "\n\n".join(parts)


# --------------------------------------------------------------------------- Office
def _docx(data: bytes) -> Extracted:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentError(f"the Word file can't be read ({type(exc).__name__})") from exc
    blocks: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(child, document)
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name if para.style is not None else "") or ""
            if style.startswith("Heading") or style == "Title":
                level = int(style[-1]) if style[-1:].isdigit() else 1
                text = "#" * min(level, 6) + " " + text
            elif style.startswith("List"):
                text = "- " + text
            blocks.append(text)
        elif tag == "tbl":
            rows = [
                " | ".join(c.text.strip() for c in row.cells) for row in Table(child, document).rows
            ]
            if rows:
                blocks.append("\n".join(rows))
    return _parts("docx", blocks, "the Word file has no text")


def _pptx(data: bytes, max_pages: int) -> Extracted:
    from pptx import Presentation

    try:
        deck = Presentation(io.BytesIO(data))
    except Exception as exc:
        raise DocumentError(f"the PowerPoint file can't be read ({type(exc).__name__})") from exc
    if len(deck.slides) > max_pages:
        raise DocumentError(f"the deck has {len(deck.slides)} slides; the limit is {max_pages}")
    slides: list[str] = []
    for slide in deck.slides:
        lines: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                lines.append(shape.text_frame.text.strip())
            elif getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    lines.append(" | ".join(c.text.strip() for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"Speaker notes: {notes}")
        slides.append(_clean("\n".join(lines)))
    if not any(slides):
        raise DocumentError("the deck has no text (only pictures)")
    return Extracted("pptx", "slide", slides)


def _xlsx(data: bytes, max_pages: int) -> Extracted:
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise DocumentError(f"the Excel file can't be read ({type(exc).__name__})") from exc
    sheets: list[str] = []
    notes: list[str] = []
    try:
        for ws in book.worksheets[:max_pages]:
            rows: list[str] = []
            for n, row in enumerate(ws.iter_rows(values_only=True)):
                if n >= SHEET_MAX_ROWS:
                    notes.append(f"sheet {ws.title!r}: only the first {SHEET_MAX_ROWS} rows")
                    break
                cells = ["" if v is None else str(v) for v in row]
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    rows.append(" | ".join(cells))
            sheets.append(f"Sheet: {ws.title}\n" + "\n".join(rows) if rows else "")
    finally:
        book.close()
    if not any(sheets):
        raise DocumentError("the workbook is empty")
    return Extracted("xlsx", "sheet", sheets, notes=notes)


# --------------------------------------------------------------------------- text
def _decode(data: bytes) -> str | None:
    """The text of a text file, or None if it is binary."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\x00" in data[:8192]:
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    sample = text[:8192]
    printable = sum(c.isprintable() or c in "\n\r\t" for c in sample)
    return text if sample and printable / len(sample) > 0.95 else None


class _HTMLText(html.parser.HTMLParser):
    _SKIP: ClassVar[set[str]] = {"script", "style", "noscript", "svg", "head"}
    _BLOCK: ClassVar[set[str]] = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section"}

    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag in self._BLOCK:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.out.append(data)


def _text(filename: str, data: bytes, max_pages: int) -> Extracted:
    text = _decode(data) or ""
    if Path(filename).suffix.lower() in (".html", ".htm") or re.match(
        r"\s*(<!doctype html|<html)", text[:200], re.I
    ):
        parser = _HTMLText()
        parser.feed(text)
        text = "".join(parser.out)
    blocks = [b for b in re.split(r"\n\s*\n", text) if b.strip()]
    result = _parts("text", blocks, "the file is empty")
    if len(result.pages) > max_pages:
        raise DocumentError(f"the file is too long ({len(result.pages)} parts of text)")
    return result


def _parts(kind: str, blocks: list[str], empty: str) -> Extracted:
    """Group paragraphs into parts of about PART_CHARS characters."""
    parts: list[str] = []
    cur = ""
    for block in blocks:
        if cur and len(cur) + len(block) > PART_CHARS:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{block}" if cur else block
    if cur:
        parts.append(cur)
    parts = [_clean(p) for p in parts]
    if sum(len(p) for p in parts) == 0:
        raise DocumentError(empty)
    return Extracted(kind, "part", parts)
