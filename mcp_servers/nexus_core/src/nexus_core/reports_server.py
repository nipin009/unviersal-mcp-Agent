"""reports: files made for the user — charts (PNG), spreadsheets (.xlsx) and documents (.docx,
.pdf) — in the workspace's reports folder. Every call adds a new file; nothing is overwritten.

NEXUS_REPORTS_WORKSPACE names the workspace folder.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Annotated, Any, cast, get_args

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from nexus_core import __version__
from nexus_core.common import run
from nexus_core.reports import Cell, ChartKind, DocFormat, ReportError, Reports

WORKSPACE = Path(os.environ.get("NEXUS_REPORTS_WORKSPACE") or Path.cwd()).resolve()
reports = Reports(WORKSPACE)

# Adds a new file and never changes or removes one.
CREATE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)

mcp = MCPServer(
    name="reports",
    version=__version__,
    instructions=(
        f"Make files for the user in {reports.root}: charts, Excel spreadsheets, Word or PDF "
        "documents. Get the numbers first (from a query, a file or a tool), then pass them "
        "exactly. After making a file, tell the user its path."
    ),
)

Filename = Annotated[
    str, Field(description="Short file name without folder, e.g. 'sales-by-region'")
]


async def _call(fn: Any, *args: Any) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(fn, *args)
    except ReportError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=CREATE)
async def make_chart(
    kind: Annotated[
        ChartKind,
        Field(description="bar, horizontal_bar, line (trends over time), pie (shares), scatter"),
    ],
    title: str,
    labels: Annotated[
        list[Cell], Field(description="One label per point (categories or dates), in order")
    ],
    series: Annotated[
        dict[str, list[float]],
        Field(
            description='Values per series, each list as long as labels: {"Revenue": [120.5, '
            "98, 143]}. Several series for a comparison; exactly one for a pie chart."
        ),
    ],
    x_label: str = "",
    y_label: str = "",
    filename: Filename = "",
) -> dict[str, Any]:
    """Draw a chart (PNG) from numbers you already have; it is shown to the user in the chat.
    Returns the file's path."""
    return await _call(reports.chart, kind, title, labels, series, x_label, y_label, filename)


@mcp.tool(annotations=CREATE)
async def write_spreadsheet(
    columns: Annotated[list[str], Field(description="Header names")],
    rows: Annotated[
        list[list[Cell]], Field(description="Rows of values, one value per column, in order")
    ],
    filename: Filename = "",
    sheet: str = "Sheet1",
) -> dict[str, Any]:
    """Save a table as an Excel spreadsheet (.xlsx) with a styled header row and filters."""
    return await _call(reports.spreadsheet, columns, rows, filename, sheet)


@mcp.tool(annotations=CREATE)
async def write_document(
    title: str,
    content: Annotated[
        str,
        Field(
            description="The text in Markdown: '## Heading', '- bullet', '1. step', "
            "'| a | b |' table rows, **bold**; blank lines between paragraphs"
        ),
    ],
    format: Annotated[str, Field(description="'docx' (Word, default) or 'pdf'")] = "docx",
    filename: Filename = "",
    charts: Annotated[
        list[str], Field(description="Paths from make_chart to include at the end")
    ] = [],  # noqa: B006 - pydantic copies defaults
) -> dict[str, Any]:
    """Write a report, letter or summary as a Word (.docx) or PDF document."""
    fmt = format.strip().lower().lstrip(".")
    if fmt not in get_args(DocFormat):
        # qwen3:8b asked for "md" when told to write "a markdown report to eval/products.md",
        # and gave up on a bare validation error; this names the tool that does it.
        raise ToolError(
            f"write_document makes only Word (docx) or PDF files, not {format!r}. For a "
            "Markdown or text file, call filesystem__write_file with the path and the content."
        )
    return await _call(reports.document, title, content, cast(DocFormat, fmt), filename, charts)


def main() -> None:
    run(mcp, port=8769)


if __name__ == "__main__":
    main()
