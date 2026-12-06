"""SQL over data files (CSV, TSV, Excel, Parquet, JSON) in the workspace, with DuckDB.

Every query gets a fresh in-memory DuckDB that can read only inside the workspace:
`allowed_directories` + `enable_external_access=false` refuse every other path, URLs and
extension downloads, and `lock_configuration` stops SQL from undoing that. Only single read
statements run (SELECT, WITH, DESCRIBE, SUMMARIZE, SHOW, EXPLAIN), so COPY ... TO, CREATE,
ATTACH and the like are refused before execution.

Relative paths are resolved from the workspace, so the process must run from it: the analysis
server changes into it at startup. DuckDB checks paths as written, so a symlink inside the
workspace that points outside it would be followed; the workspace holds only files the user or
the approved filesystem tools put there.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import decimal
import uuid
from pathlib import Path
from typing import Any

import duckdb

DATA_SUFFIXES = {".csv", ".tsv", ".txt", ".parquet", ".json", ".jsonl", ".ndjson", ".xlsx"}
ALLOWED = {"SELECT", "EXPLAIN"}


class DataError(Exception):
    pass


class DataFiles:
    def __init__(self, workspace: Path, timeout_s: float = 30.0, memory_limit: str = "1GB") -> None:
        self.workspace = workspace.resolve()
        self.timeout_s = timeout_s
        self.memory_limit = memory_limit
        self.excel = self._probe_excel()

    def _probe_excel(self) -> bool:
        try:
            duckdb.connect(":memory:").execute("LOAD excel")
            return True
        except duckdb.Error:
            return False

    def _connect(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect(
            ":memory:",
            config={
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
                "memory_limit": self.memory_limit,
                "threads": 2,
            },
        )
        if self.excel:
            con.execute("LOAD excel")
        con.execute("SET allowed_directories = ?", [[f"{self.workspace}/"]])
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
        return con

    def relative(self, path: str) -> str:
        """A workspace-relative path for `path` (relative, or absolute inside the workspace)."""
        p = Path(path.strip())
        if p.is_absolute():
            try:
                p = p.resolve().relative_to(self.workspace)
            except ValueError as exc:
                raise DataError(f"{path} is outside the workspace {self.workspace}") from exc
        full = (self.workspace / p).resolve()
        if not full.is_relative_to(self.workspace):
            raise DataError(f"{path} is outside the workspace {self.workspace}")
        if not full.is_file():
            raise DataError(
                f"no file {p} in the workspace; list the files with the filesystem tools"
            )
        return str(full.relative_to(self.workspace))

    def reader(self, rel: str) -> str:
        quoted = "'" + rel.replace("'", "''") + "'"
        suffix = Path(rel).suffix.lower()
        if suffix == ".xlsx":
            if not self.excel:
                raise DataError("Excel support is not installed; save the sheet as CSV")
            return f"read_xlsx({quoted})"
        if suffix in (".tsv", ".txt"):
            return f"read_csv({quoted})"
        return quoted

    async def describe(self, path: str, sample_rows: int = 5) -> dict[str, Any]:
        rel = self.relative(path)
        if Path(rel).suffix.lower() not in DATA_SUFFIXES:
            raise DataError(f"{rel} is not a data file ({', '.join(sorted(DATA_SUFFIXES))})")
        source = self.reader(rel)

        def work(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
            columns = con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
            count = con.execute(f"SELECT count(*) FROM {source}").fetchone()
            sample = con.execute(f"SELECT * FROM {source} LIMIT {int(sample_rows)}")
            return {
                "file": rel,
                "sql_source": source,
                "row_count": count[0] if count else 0,
                "columns": [{"name": c[0], "type": c[1]} for c in columns],
                "sample_rows": [[_json(v) for v in row] for row in sample.fetchall()],
            }

        return await self._run(work)

    async def query(self, sql: str, max_rows: int = 200) -> dict[str, Any]:
        sql = sql.strip().rstrip(";").strip()
        if not sql:
            raise DataError("empty query")

        def work(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
            try:
                statements = con.extract_statements(sql)
            except duckdb.Error as exc:
                raise DataError(_message(exc)) from exc
            if len(statements) != 1:
                raise DataError("send exactly one SQL statement")
            kind = statements[0].type.name
            if kind not in ALLOWED:
                raise DataError(
                    f"{kind} statements are not allowed: this tool only reads (SELECT, WITH, "
                    "DESCRIBE, SUMMARIZE); write results to a file with the filesystem tools"
                )
            cur = con.execute(sql)
            names = [d[0] for d in cur.description or []]
            types = [str(d[1]) for d in cur.description or []]
            rows = cur.fetchmany(max_rows + 1)
            return {
                "columns": names,
                "column_types": types,
                "rows": [[_json(v) for v in row] for row in rows[:max_rows]],
                "row_count": min(len(rows), max_rows),
                "truncated": len(rows) > max_rows,
            }

        return await self._run(work)

    async def _run(self, work: Any) -> dict[str, Any]:
        con = self._connect()
        job = asyncio.ensure_future(asyncio.to_thread(work, con))
        try:
            return await asyncio.wait_for(asyncio.shield(job), self.timeout_s)
        except TimeoutError as exc:
            con.interrupt()  # the query stops at its next check; wait so close() is safe
            with contextlib.suppress(Exception):
                await job
            raise DataError(f"the query took longer than {self.timeout_s:.0f} s") from exc
        except duckdb.Error as exc:
            raise DataError(_message(exc)) from exc
        finally:
            con.close()


def _message(exc: Exception) -> str:
    text = str(exc).strip()
    return text[:1500]


def _json(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return value[:64].hex()
    if isinstance(value, list | tuple):
        return [_json(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    return str(value)
