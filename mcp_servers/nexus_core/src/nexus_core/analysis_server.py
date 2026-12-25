"""analysis: exact computation and data analysis over the workspace — a Python sandbox (Monty)
and SQL over data files (DuckDB). Both only read: nothing here can change a file.

NEXUS_ANALYSIS_WORKSPACE names the workspace folder; the server runs from inside it so that
relative paths work in both tools.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from nexus_core import __version__
from nexus_core.common import READ, run
from nexus_core.datafiles import DataError, DataFiles
from nexus_core.sandbox import Sandbox, SandboxError

WORKSPACE = Path(os.environ.get("NEXUS_ANALYSIS_WORKSPACE") or Path.cwd()).resolve()
# "none": computation only, for a server shared with people who must not read the files.
NO_FILES = os.environ.get("NEXUS_ANALYSIS_WORKSPACE", "").strip().lower() == "none"

mcp = MCPServer(
    name="analysis",
    version=__version__,
    instructions="Exact computation: run_python runs Python code. There are no files to read."
    if NO_FILES
    else (
        f"Computation and data analysis. The workspace folder is {WORKSPACE}; relative paths "
        "start there, and files can only be read. For a data file (CSV, Excel, Parquet, JSON), "
        "call describe_data_file first, then answer with query_data_files (SQL). Use "
        "run_python for multi-step calculations, simulations or text processing."
    ),
)
_sandbox: Sandbox | None = None
_data: DataFiles | None = None


def sandbox() -> Sandbox:
    global _sandbox
    if _sandbox is None:
        _sandbox = Sandbox(WORKSPACE if WORKSPACE.is_dir() and not NO_FILES else None)
    return _sandbox


def data() -> DataFiles:
    global _data
    if _data is None:
        if NO_FILES:
            raise ToolError("this server has no files")
        if not WORKSPACE.is_dir():
            raise ToolError(f"the workspace folder {WORKSPACE} does not exist")
        os.chdir(WORKSPACE)  # DuckDB resolves relative paths from the working directory
        _data = DataFiles(WORKSPACE)
    return _data


@mcp.tool(annotations=READ)
async def run_python(
    code: Annotated[
        str,
        Field(
            description="Python code. print() what you need; the value of the last line is "
            "also returned."
        ),
    ],
) -> dict[str, Any]:
    """Run Python code in a secure sandbox and return its printed output and the value of the
    last expression. Standard library only (math, statistics, decimal, datetime, json, csv, re,
    random, itertools, collections), no numpy/pandas, no network. Files in the workspace can be
    read with open() but not written. Limits: 10 seconds, 256 MB."""
    try:
        return await sandbox().run(code)
    except SandboxError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ)
async def describe_data_file(
    path: Annotated[
        str, Field(description="File path, relative to the workspace (e.g. 'reports/sales.csv')")
    ],
) -> dict[str, Any]:
    """Look at a data file (CSV, TSV, Excel .xlsx, Parquet, JSON) before querying it: its
    columns and their types, the row count, a few sample rows, and how to name it in SQL."""
    try:
        return await data().describe(path)
    except DataError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ)
async def query_data_files(
    sql: Annotated[
        str,
        Field(
            description="One DuckDB SELECT. Name files by their workspace path in quotes: "
            "SELECT region, sum(amount) FROM 'reports/sales.csv' GROUP BY region. "
            "Excel: FROM read_xlsx('book.xlsx', sheet='Sheet1')."
        ),
    ],
    max_rows: Annotated[int, Field(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    """Answer questions about data files in the workspace with SQL (DuckDB dialect): filter,
    aggregate, join several files, compute statistics. Read-only."""
    try:
        return await data().query(sql, max_rows)
    except DataError as exc:
        raise ToolError(str(exc)) from exc


def main() -> None:
    run(mcp, port=8767)


if __name__ == "__main__":
    main()
