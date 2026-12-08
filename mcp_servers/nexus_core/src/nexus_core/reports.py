"""Files the assistant makes for the user: charts (PNG), spreadsheets (.xlsx) and documents
(.docx or .pdf), written to the `reports` folder of the workspace.

Nothing here overwrites or deletes: a name already taken gets a numbered suffix, so every
call only adds a new file. Document text is simple Markdown: `#` headings, `-` or `1.`
lists, `|` tables, **bold**, and paragraphs separated by blank lines.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

ChartKind = Literal["bar", "horizontal_bar", "line", "pie", "scatter"]
DocFormat = Literal["docx", "pdf"]
Cell = str | int | float | bool | None

MAX_POINTS = 5000
MAX_ROWS = 100_000
_SLUG = re.compile(r"[^A-Za-z0-9._ -]+")
# Colours that read well on white and stay distinct for colour-blind readers (Okabe-Ito).
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442", "#000000"]


class ReportError(Exception):
    """Bad input or a file that can't be made; the message is for the model."""


class Reports:
    def __init__(self, workspace: Path, folder: str = "reports") -> None:
        self.workspace = workspace.resolve()
        self.root = self.workspace / folder

    # ------------------------------------------------------------------ paths
    def _target(self, filename: str, ext: str) -> Path:
        stem = _SLUG.sub("", Path(filename).name).strip(" .") if filename else ""
        stem = re.sub(r"\.(png|xlsx|docx|pdf)$", "", stem, flags=re.I)
        stem = re.sub(r"[\s_]+", "-", stem).strip("-").lower() or f"{ext}-{_stamp()}"
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{stem[:80]}.{ext}"
        n = 2
        while path.exists():
            path = self.root / f"{stem[:80]}-{n}.{ext}"
            n += 1
        return path

    def _done(self, path: Path, **extra: Any) -> dict[str, Any]:
        rel = path.relative_to(self.workspace).as_posix()
        return {"path": rel, "absolute_path": str(path), "bytes": path.stat().st_size, **extra}

    def resolve(self, rel: str) -> Path:
        """A path inside the reports folder (for embedding a chart in a document)."""
        p = (self.workspace / rel).resolve()
        if not p.is_relative_to(self.root.resolve()) or not p.is_file():
            raise ReportError(f"{rel!r} is not a file in {self.root.name}/ (use make_chart's path)")
        return p

    # ------------------------------------------------------------------ charts
    def chart(
        self,
        kind: ChartKind,
        title: str,
        labels: Sequence[Cell],
        series: dict[str, Sequence[float]],
        x_label: str = "",
        y_label: str = "",
        filename: str = "",
    ) -> dict[str, Any]:
        if not labels:
            raise ReportError("labels is empty: give one label per data point")
        if not series:
            raise ReportError('series is empty: give e.g. {"Revenue": [10, 20, 30]}')
        n = len(labels)
        if n > MAX_POINTS:
            raise ReportError(f"too many points ({n}); at most {MAX_POINTS}")
        for name, values in series.items():
            if len(values) != n:
                raise ReportError(
                    f"series {name!r} has {len(values)} values but there are {n} labels"
                )
        if kind == "pie":
            if len(series) != 1:
                raise ReportError("a pie chart takes exactly one series")
            if any(v < 0 for v in next(iter(series.values()))):
                raise ReportError("a pie chart can't show negative values; use a bar chart")

        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        names = [str(x) for x in labels]
        fig, ax = plt.subplots(figsize=(9, 5.5), dpi=120)
        try:
            if kind == "pie":
                values = list(next(iter(series.values())))
                ax.pie(
                    values,
                    labels=names,
                    autopct="%1.1f%%",
                    startangle=90,
                    counterclock=False,
                    colors=[PALETTE[i % len(PALETTE)] for i in range(n)],
                    wedgeprops={"linewidth": 1, "edgecolor": "white"},
                )
                ax.axis("equal")
            else:
                self._xy(ax, kind, names, series)
                ax.set_xlabel(x_label)
                ax.set_ylabel(y_label)
                ax.spines[["top", "right"]].set_visible(False)
                if len(series) > 1:
                    ax.legend(frameon=False)
            ax.set_title(title, loc="left", fontsize=13, fontweight="bold")
            fig.tight_layout()
            path = self._target(filename or title, "png")
            fig.savefig(path)
        finally:
            plt.close(fig)
        return self._done(path, kind=kind, points=n, series=list(series))

    @staticmethod
    def _xy(ax: Any, kind: str, names: list[str], series: dict[str, Sequence[float]]) -> None:
        count = len(series)
        positions = list(range(len(names)))
        if kind in ("bar", "horizontal_bar"):
            width = 0.8 / count
            for i, (name, values) in enumerate(series.items()):
                offset = [p - 0.4 + width * (i + 0.5) for p in positions]
                draw = ax.barh if kind == "horizontal_bar" else ax.bar
                draw(offset, list(values), width, label=name, color=PALETTE[i % len(PALETTE)])
            if kind == "horizontal_bar":
                ax.set_yticks(positions, names)
                ax.invert_yaxis()  # first label on top, as in a table
                ax.grid(axis="x", alpha=0.3)
            else:
                ax.set_xticks(
                    positions,
                    names,
                    rotation=30 if len(names) > 6 else 0,
                    ha="right" if len(names) > 6 else "center",
                )
                ax.grid(axis="y", alpha=0.3)
            ax.set_axisbelow(True)
            return
        for i, (name, values) in enumerate(series.items()):
            color = PALETTE[i % len(PALETTE)]
            if kind == "scatter":
                ax.scatter(positions, list(values), label=name, color=color)
            else:
                ax.plot(
                    positions,
                    list(values),
                    label=name,
                    color=color,
                    linewidth=2,
                    marker="o" if len(names) <= 30 else None,
                )
        step = max(1, len(names) // 12)  # at most ~12 tick labels
        ax.set_xticks(positions[::step], names[::step], rotation=30 if step > 1 else 0)
        ax.grid(alpha=0.3)

    # ------------------------------------------------------------------ spreadsheets
    def spreadsheet(
        self,
        columns: Sequence[str],
        rows: Sequence[Sequence[Cell]],
        filename: str = "",
        sheet: str = "Sheet1",
    ) -> dict[str, Any]:
        if not columns:
            raise ReportError("columns is empty: give the header names")
        if len(rows) > MAX_ROWS:
            raise ReportError(f"too many rows ({len(rows)}); at most {MAX_ROWS}")
        for i, row in enumerate(rows):
            if len(row) != len(columns):
                raise ReportError(
                    f"row {i + 1} has {len(row)} values but there are {len(columns)} columns"
                )
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = (_SLUG.sub("", sheet) or "Sheet1")[:31]
        ws.append(list(columns))
        for row in rows:
            ws.append([_cell(v) for v in row])
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="0072B2")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, name in enumerate(columns, start=1):
            longest = max([len(str(name))] + [len(str(r[i - 1])) for r in rows[:500]])
            ws.column_dimensions[get_column_letter(i)].width = min(max(longest + 2, 8), 60)
        path = self._target(filename or "table", "xlsx")
        wb.save(path)
        return self._done(path, rows=len(rows), columns=len(columns))

    # ------------------------------------------------------------------ documents
    def document(
        self,
        title: str,
        content: str,
        fmt: DocFormat = "docx",
        filename: str = "",
        images: Sequence[str] = (),
    ) -> dict[str, Any]:
        if not content.strip():
            raise ReportError("content is empty")
        pictures = [self.resolve(p) for p in images]
        blocks = parse_markdown(content)
        path = self._target(filename or title, fmt)
        if fmt == "docx":
            _write_docx(path, title, blocks, pictures)
        else:
            _write_pdf(path, title, blocks, pictures)
        return self._done(path, format=fmt, blocks=len(blocks))


def _stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def _cell(v: Cell) -> Cell:
    """Numbers given as text ("1,234.5") become numbers, so sums and sorting work in Excel."""
    if isinstance(v, str):
        s = v.replace(",", "").strip()
        if re.fullmatch(r"-?\d+", s):
            return int(s)
        if re.fullmatch(r"-?\d*\.\d+(e-?\d+)?", s, re.I):
            return float(s)
    return v


# ---------------------------------------------------------------------- markdown
Block = tuple[str, Any]  # (kind, data): heading (level, text), para, bullet, number, table


def parse_markdown(text: str) -> list[Block]:
    blocks: list[Block] = []
    para: list[str] = []
    table: list[list[str]] = []

    def flush() -> None:
        if para:
            blocks.append(("para", " ".join(para)))
            para.clear()
        if table:
            rows = [r for r in table if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
            if rows:
                blocks.append(("table", rows))
            table.clear()

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("|"):
            if para:
                flush()
            table.append([c.strip() for c in line.strip("|").split("|")])
            continue
        if table:
            flush()
        if not line:
            flush()
        elif m := re.match(r"^(#{1,3})\s+(.*)", line):
            flush()
            blocks.append(("heading", (len(m.group(1)), m.group(2))))
        elif m := re.match(r"^[-*•]\s+(.*)", line):
            flush()
            blocks.append(("bullet", m.group(1)))
        elif m := re.match(r"^\d+[.)]\s+(.*)", line):
            flush()
            blocks.append(("number", m.group(1)))
        else:
            para.append(line)
    flush()
    return blocks


def _runs(text: str) -> list[tuple[str, bool]]:
    """Text split into (piece, bold) by **bold** markers."""
    parts = re.split(r"\*\*(.+?)\*\*", text)
    return [(p, i % 2 == 1) for i, p in enumerate(parts) if p]


def _write_docx(path: Path, title: str, blocks: list[Block], pictures: list[Path]) -> None:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.add_heading(title, level=0)
    for kind, data in blocks:
        if kind == "heading":
            doc.add_heading(data[1], level=data[0])
            continue
        if kind == "table":
            table = doc.add_table(rows=0, cols=max(len(r) for r in data))
            table.style = "Light Grid Accent 1"
            for i, row in enumerate(data):
                cells = table.add_row().cells
                for j, value in enumerate(row):
                    cells[j].text = value.replace("**", "")
                    if i == 0:
                        for run in cells[j].paragraphs[0].runs:
                            run.bold = True
            continue
        style = {"bullet": "List Bullet", "number": "List Number"}.get(kind)
        p = doc.add_paragraph(style=style)
        for piece, bold in _runs(data):
            p.add_run(piece).bold = bold
    for picture in pictures:
        doc.add_picture(str(picture), width=Inches(6))
    doc.save(str(path))


def _write_pdf(path: Path, title: str, blocks: list[Block], pictures: list[Path]) -> None:
    import matplotlib
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    fonts = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    pdf = FPDF(format="A4")
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, margin=20)
    pdf.add_font("DejaVu", "", str(fonts / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(fonts / "DejaVuSans-Bold.ttf"))
    pdf.add_page()
    pdf.set_title(title)
    width = pdf.epw

    pdf.set_font("DejaVu", "B", 20)
    pdf.multi_cell(width, 10, title, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)
    number = 0
    for kind, data in blocks:
        number = number + 1 if kind == "number" else 0
        if kind == "heading":
            pdf.ln(2)
            pdf.set_font("DejaVu", "B", {1: 16, 2: 13}.get(data[0], 11.5))
            pdf.multi_cell(width, 8, data[1].replace("**", ""), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(1)
        elif kind == "table":
            pdf.set_font("DejaVu", "", 9.5)
            with pdf.table(text_align="LEFT", line_height=6) as t:
                for row in data:
                    r = t.row()
                    for value in row:
                        r.cell(value.replace("**", ""))
            pdf.ln(3)
        else:
            pdf.set_font("DejaVu", "", 11)
            bullet = {"bullet": "•  ", "number": f"{number}.  "}.get(kind, "")
            if bullet:
                pdf.set_x(pdf.l_margin + 4)
            pdf.multi_cell(
                width - (4 if bullet else 0),
                6,
                bullet + data,
                markdown=True,
                new_x=XPos.LMARGIN,
                new_y=YPos.NEXT,
            )
            pdf.ln(1 if bullet else 3)
    for picture in pictures:
        pdf.image(str(picture), w=width)
        pdf.ln(3)
    pdf.output(str(path))
