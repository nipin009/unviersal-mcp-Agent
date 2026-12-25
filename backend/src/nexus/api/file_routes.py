"""Files the agent made (the `reports` MCP server): charts shown in the chat, and spreadsheets and
documents to download; also images tools returned (reports/images). Only files under
workspace/reports are served, and only to the user they were made for (the folder is shared)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse

from nexus.api.deps import runtime
from nexus.security.auth import CurrentUser

router = APIRouter(prefix="/files", tags=["files"])

MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}


def report_file(workspace: Path, rel: str) -> Path:
    """The file `rel` (as the reports server returns it, e.g. "reports/sales.png"), if it is a
    report file; raises 404 for anything else, including paths that leave the folder."""
    root = (workspace / "reports").resolve()
    path = (workspace / rel).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() not in MEDIA or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")
    return path


@router.get("/reports")
async def get_report(path: str, user: CurrentUser, request: Request) -> FileResponse:
    workspace = runtime(request).settings.workspace_dir
    file = report_file(workspace, path)
    rel = file.relative_to(workspace.resolve()).as_posix()
    if not await request.app.state.files.may_open(str(user.id), rel, admin=user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")
    media = MEDIA[file.suffix.lower()]
    return FileResponse(
        file,
        media_type=media,
        filename=file.name,
        content_disposition_type="inline" if media.startswith("image/") else "attachment",
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )
