"""Report files are served only from workspace/reports."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException
from nexus.api.file_routes import report_file


def test_only_report_files_are_served(tmp_path: Path) -> None:
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "c.png").write_bytes(b"png")
    (tmp_path / "reports" / "notes.txt").write_text("x")
    (tmp_path / "secret.pdf").write_text("x")
    assert report_file(tmp_path, "reports/c.png") == (tmp_path / "reports" / "c.png").resolve()
    for bad in (
        "reports/notes.txt",
        "secret.pdf",
        "reports/../secret.pdf",
        "reports/none.png",
        "/etc/hosts",
    ):
        with pytest.raises(HTTPException) as err:
            report_file(tmp_path, bad)
        assert err.value.status_code == 404, bad
