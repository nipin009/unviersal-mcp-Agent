"""Uploads of any kind: detection, text of each part, OCR, the vision model, citations."""

from __future__ import annotations

import io
from typing import Any

import pytest
from fakes import ScriptedModel
from langchain_core.messages import AIMessage, HumanMessage
from nexus.documents.formats import detect, extract, image_text, load_image
from nexus.documents.library import cite
from nexus.documents.ocr import OCR, lines_of
from nexus.documents.pdf import DocumentError
from nexus.documents.vision import Vision, VisionError
from PIL import Image, ImageDraw, ImageFont


def picture(lines: list[str], size: tuple[int, int] = (900, 420), mode: str = "RGB") -> Image.Image:
    img = Image.new(mode, size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=34)
    for i, line in enumerate(lines):
        draw.text((40, 40 + i * 70), line, font=font, fill="black")
    return img


def encoded(img: Image.Image, fmt: str = "PNG", **kw: Any) -> bytes:
    out = io.BytesIO()
    img.save(out, fmt, **kw)
    return out.getvalue()


RECEIPT = ["CAFE AURORA RECEIPT", "Masala chai 120.00", "TOTAL INR 400.50"]


# --------------------------------------------------------------------------- detection
def test_detects_kinds_from_content() -> None:
    img = picture(["x"])
    assert detect("a.png", encoded(img)) == "image"
    assert detect("photo", encoded(img, "JPEG")) == "image"  # no extension needed
    assert detect("a.webp", encoded(img, "WEBP")) == "image"
    assert detect("a.gif", encoded(img, "GIF")) == "image"
    assert detect("a.pdf", encoded(img, "PDF")) == "pdf"
    assert detect("notes.md", "# Hi\n\nnamaste 🙏".encode()) == "text"
    assert detect("data.csv", b"a,b\n1,2\n") == "text"
    for name, data, why in [
        ("x.doc", b"\xd0\xcf\x11\xe0" + b"\0" * 64, "save it as .docx"),
        ("x.bin", bytes(range(256)) * 8, "Supported: PDF, pictures"),
        ("x.zip", _zip({"a.txt": "hi"}), "isn't supported"),
        ("x.docx", b"PK\x03\x04broken", "damaged"),
    ]:
        with pytest.raises(DocumentError, match=why):
            detect(name, data)


def _zip(files: dict[str, str]) -> bytes:
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return out.getvalue()


# --------------------------------------------------------------------------- pictures
def test_picture_text_is_read_and_picture_kept() -> None:
    got = extract("receipt.png", encoded(picture(RECEIPT)), max_pages=5, ocr=OCR())
    assert (got.kind, got.unit, len(got.pages)) == ("image", "image", 1)
    text = got.pages[0]
    assert "CAFE AURORA RECEIPT" in text and "400.50" in text
    assert text.index("Masala") < text.index("TOTAL")  # reading order
    assert got.image is not None and got.image[:3] == b"\xff\xd8\xff"  # kept as JPEG


def test_picture_is_upright_flattened_and_bounded() -> None:
    img = picture(["x"], size=(300, 100))
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90° clockwise to display"
    rotated = load_image(encoded(img, "JPEG", exif=exif))
    assert rotated.size == (100, 300)
    transparent = load_image(encoded(Image.new("RGBA", (10, 10), (0, 0, 0, 0))))
    assert transparent.mode == "RGB" and transparent.getpixel((5, 5)) == (255, 255, 255)
    big = extract("big.png", encoded(Image.new("RGB", (5000, 1000), "white")), max_pages=5)
    assert big.image is not None and max(Image.open(io.BytesIO(big.image)).size) == 2048
    with pytest.raises(DocumentError, match="can't be opened"):
        extract("x.png", b"\x89PNG\r\n\x1a\n" + b"garbage", max_pages=5)


def test_heic_photos_are_read() -> None:
    pytest.importorskip("pillow_heif")
    try:
        data = encoded(picture(["x"], size=(64, 64)), "HEIF")
    except Exception:  # pragma: no cover - wheel built without an encoder
        pytest.skip("no HEIF encoder")
    assert detect("IMG_0001.HEIC", data) == "image"
    assert extract("IMG_0001.HEIC", data, max_pages=5).image is not None


def test_image_text_combines_description_and_ocr() -> None:
    both = image_text("A receipt on a table.", "TOTAL 400.50")
    assert both.index("Description") < both.index("TOTAL 400.50")
    assert image_text(None, "") == ""
    assert image_text(None, "TOTAL").startswith("Text found in the picture")


def test_ocr_lines_are_grouped_and_ordered() -> None:
    def box(x: float, y: float, w: float = 100, h: float = 20) -> list[tuple[float, float]]:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]

    # out of order, with a price in a second column slightly lower than its item
    boxes = [box(500, 62), box(10, 10), box(10, 60), box(130, 11, 40)]
    assert lines_of(boxes, ["120.00", "Masala", "Chai", "x2"]) == "Masala x2\nChai\t120.00"


# --------------------------------------------------------------------------- scanned PDFs
def test_scanned_pdf_pages_are_read_with_ocr() -> None:
    scan = encoded(picture(RECEIPT), "PDF", resolution=100)
    got = extract("scan.pdf", scan, max_pages=5, ocr=OCR())
    assert got.kind == "pdf" and "400.50" in got.pages[0]
    assert got.notes == ["text recognized (OCR) on page 1"]
    with pytest.raises(DocumentError, match="OCR"):
        extract("scan.pdf", scan, max_pages=5, ocr=None)
    blank = encoded(Image.new("RGB", (300, 300), "white"), "PDF")
    with pytest.raises(DocumentError, match="even with text recognition"):
        extract("blank.pdf", blank, max_pages=5, ocr=OCR())


def test_ocr_page_limit_is_reported() -> None:
    pages = [picture([f"Page {i} text here"]) for i in range(3)]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:])
    got = extract("scan.pdf", out.getvalue(), max_pages=5, ocr=OCR(), ocr_max_pages=2)
    assert got.notes == [
        "text recognized (OCR) on pages 1-2",
        "1 more scanned pages were not read (OCR limit)",
    ]


# --------------------------------------------------------------------------- Office, text
def test_word_document() -> None:
    import docx

    d = docx.Document()
    d.add_heading("Trip plan", 1)
    d.add_paragraph("Fly to Goa on 12 January.")
    t = d.add_table(rows=2, cols=2)
    for (r, c), v in {(0, 0): "Day", (0, 1): "Plan", (1, 0): "1", (1, 1): "Beach"}.items():
        t.cell(r, c).text = v
    out = io.BytesIO()
    d.save(out)
    got = extract("plan.docx", out.getvalue(), max_pages=5)
    assert (got.kind, got.unit, len(got.pages)) == ("docx", "part", 1)
    assert got.pages[0] == "# Trip plan\n\nFly to Goa on 12 January.\n\nDay | Plan\n1 | Beach"


def test_powerpoint_slides_with_notes() -> None:
    from pptx import Presentation

    deck = Presentation()
    s1 = deck.slides.add_slide(deck.slide_layouts[1])
    s1.shapes.title.text = "Q3 results"
    s1.placeholders[1].text = "Revenue up 12%"
    s1.notes_slide.notes_text_frame.text = "Mention churn"
    deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = "Next steps"
    out = io.BytesIO()
    deck.save(out)
    got = extract("deck.pptx", out.getvalue(), max_pages=5)
    assert (got.kind, got.unit) == ("pptx", "slide")
    assert got.pages == ["Q3 results\nRevenue up 12%\nSpeaker notes: Mention churn", "Next steps"]
    with pytest.raises(DocumentError, match="limit is 1"):
        extract("deck.pptx", out.getvalue(), max_pages=1)


def test_excel_sheets() -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sales"
    ws.append(["Region", "Amount", None])
    ws.append(["North", 120])
    wb.create_sheet("Empty")
    out = io.BytesIO()
    wb.save(out)
    got = extract("book.xlsx", out.getvalue(), max_pages=5)
    assert (got.kind, got.unit) == ("xlsx", "sheet")
    assert got.pages == ["Sheet: Sales\nRegion | Amount\nNorth | 120", ""]


def test_text_and_html_files() -> None:
    page = b"<html><head><style>p{}</style></head><body><h1>Hi</h1><p>World</p><script>x()</script>"
    assert extract("p.html", page, max_pages=5).pages == ["Hi\n\nWorld"]
    long = "\n\n".join(f"Paragraph {i} " + "word " * 150 for i in range(20)).encode()
    got = extract("notes.txt", long, max_pages=50)
    assert got.unit == "part" and len(got.pages) > 3
    assert all(len(p) <= 4000 + 800 for p in got.pages)
    assert extract("u16.txt", "héllo".encode("utf-16"), max_pages=5).pages == ["héllo"]
    with pytest.raises(DocumentError, match="empty"):
        extract("e.txt", b"   \n\n  ", max_pages=5)
    with pytest.raises(DocumentError, match="too long"):
        extract("notes.txt", long, max_pages=2)


def test_citations_per_unit() -> None:
    assert cite("r.pdf", "page", 9, 3, 3) == "r.pdf, p. 3"
    assert cite("r.pdf", "page", 9, 3, 4) == "r.pdf, pp. 3-4"
    assert cite("d.pptx", "slide", 9, 2, 2) == "d.pptx, slide 2"
    assert cite("b.xlsx", "sheet", 2, 1, 2) == "b.xlsx, sheets 1-2"
    assert cite("photo.jpg", "image", 1, 1, 1) == "photo.jpg"
    assert cite("n.txt", "part", 1, 1, 1) == "n.txt"
    assert cite("n.txt", "part", 3, 2, 2) == "n.txt, part 2"


# --------------------------------------------------------------------------- vision model
async def test_vision_shows_the_picture_to_the_model() -> None:
    model = ScriptedModel(script=[AIMessage("A receipt."), AIMessage("The total is 400.50.")])
    vision = Vision(model, "ollama:test-vl")
    jpeg = encoded(picture(RECEIPT, size=(3000, 1500)), "JPEG")
    assert await vision.describe(jpeg) == "A receipt."
    assert await vision.ask(jpeg, "What is the total?") == "The total is 400.50."
    sent = model.seen[1][0]
    assert isinstance(sent, HumanMessage) and isinstance(sent.content, list)
    text, image = sent.content
    assert isinstance(text, dict) and "Question: What is the total?" in text["text"]
    assert isinstance(image, dict) and image["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )
    import base64

    shown = Image.open(io.BytesIO(base64.b64decode(image["image_url"]["url"].split(",", 1)[1])))
    assert max(shown.size) == 1536  # scaled down for the model


class _Failing(ScriptedModel):
    error: str = ""

    async def ainvoke(self, *a: Any, **kw: Any) -> Any:  # type: ignore[override]
        raise RuntimeError(self.error)


async def test_vision_errors_are_explained() -> None:
    jpeg = encoded(picture(["x"], size=(50, 50)), "JPEG")
    missing = Vision(
        _Failing(script=[], error="model 'qwen3-vl:8b' not found"), "ollama:qwen3-vl:8b"
    )
    with pytest.raises(VisionError, match="ollama pull qwen3-vl:8b"):
        await missing.describe(jpeg)
    down = Vision(_Failing(script=[], error="Connection refused"), "ollama:qwen3-vl:8b")
    with pytest.raises(VisionError, match="Ollama isn't reachable"):
        await down.describe(jpeg)
    empty = Vision(ScriptedModel(script=[AIMessage("  ")]), "ollama:x")
    with pytest.raises(VisionError, match="empty"):
        await empty.describe(jpeg)
