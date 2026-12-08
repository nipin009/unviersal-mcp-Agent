"""reports: charts, spreadsheets and documents are made as new files and never overwrite."""

from __future__ import annotations

from pathlib import Path

import pytest
from nexus_core.reports import ReportError, Reports, parse_markdown


@pytest.fixture
def reports(tmp_path: Path) -> Reports:
    return Reports(tmp_path)


def test_chart_is_a_png_and_names_never_collide(reports: Reports) -> None:
    first = reports.chart("bar", "Sales by Region", ["n", "s"], {"2026": [3, 4]})
    again = reports.chart("bar", "Sales by Region", ["n", "s"], {"2026": [5, 6]})
    assert first["path"] == "reports/sales-by-region.png"
    assert again["path"] == "reports/sales-by-region-2.png"
    assert (reports.workspace / first["path"]).read_bytes()[:4] == b"\x89PNG"


@pytest.mark.parametrize("kind", ["line", "scatter", "horizontal_bar", "pie"])
def test_every_kind_renders(reports: Reports, kind: str) -> None:
    out = reports.chart(kind, "t", ["a", "b", "c"], {"v": [1, 2, 3]}, filename=kind)  # type: ignore[arg-type]
    assert out["points"] == 3 and out["bytes"] > 1000


@pytest.mark.parametrize(
    ("labels", "series", "kind", "message"),
    [
        (["a", "b"], {"v": [1]}, "bar", "has 1 values but there are 2 labels"),
        (["a"], {}, "bar", "series is empty"),
        (["a", "b"], {"x": [1, 2], "y": [3, 4]}, "pie", "exactly one series"),
        (["a", "b"], {"x": [1, -2]}, "pie", "negative"),
    ],
)
def test_chart_input_errors_explain_the_fix(
    reports: Reports, labels: list[str], series: dict[str, list[float]], kind: str, message: str
) -> None:
    with pytest.raises(ReportError, match=message):
        reports.chart(kind, "t", labels, series)  # type: ignore[arg-type]


def test_filenames_stay_in_the_reports_folder(reports: Reports) -> None:
    out = reports.chart("bar", "t", ["a"], {"v": [1]}, filename="../../etc/passwd.png")
    assert out["path"] == "reports/passwd.png"


def test_spreadsheet_turns_numeric_text_into_numbers(reports: Reports) -> None:
    from openpyxl import load_workbook

    out = reports.spreadsheet(["region", "amount"], [["north", "1,200.5"], ["south", 98]], "t")
    ws = load_workbook(reports.workspace / out["path"]).active
    assert ws is not None
    assert [c.value for c in ws[2]] == ["north", 1200.5]
    assert ws["A1"].font.bold and ws.freeze_panes == "A2"
    with pytest.raises(ReportError, match="row 1 has 1 values"):
        reports.spreadsheet(["a", "b"], [["x"]])


MD = """## Summary
Revenue grew **12%**.

- North led
1. Keep going

| Region | 2026 |
|---|---|
| north | 130 |"""


def test_markdown_blocks() -> None:
    assert parse_markdown(MD) == [
        ("heading", (2, "Summary")),
        ("para", "Revenue grew **12%**."),
        ("bullet", "North led"),
        ("number", "Keep going"),
        ("table", [["Region", "2026"], ["north", "130"]]),
    ]


def test_docx_and_pdf_with_a_chart(reports: Reports) -> None:
    from docx import Document

    chart = reports.chart("bar", "c", ["a"], {"v": [1]})["path"]
    docx = reports.document("Q4 \u2013 café report", MD, "docx", images=[chart])
    text = "\n".join(p.text for p in Document(str(reports.workspace / docx["path"])).paragraphs)
    assert "Revenue grew 12%." in text and "Q4 \u2013 café report" in text
    pdf = reports.document("Q4 \u2013 café report", MD, "pdf", images=[chart])
    assert (reports.workspace / pdf["path"]).read_bytes()[:5] == b"%PDF-"
    with pytest.raises(ReportError, match="not a file"):
        reports.document("x", "y", images=["../secret.png"])


async def test_write_document_points_markdown_requests_to_the_filesystem() -> None:
    from mcp.server.mcpserver.exceptions import ToolError
    from nexus_core import reports_server

    with pytest.raises(ToolError, match="filesystem__write_file"):
        await reports_server.write_document("Products", "## Count\n12", format="md")
