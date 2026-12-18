"""Images a tool returns (MCP image content), saved so the chat can show them to the user.

The model gets only a short note in their place (see `result_to_text`); the files go under
workspace/reports/images, which `api/file_routes.py` serves."""

from __future__ import annotations

import base64
import binascii
import hashlib
from pathlib import Path

import structlog
from mcp.types import BlobResourceContents, CallToolResult, EmbeddedResource, ImageContent

log = structlog.get_logger(__name__)

EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
MAX_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 8


def _blocks(result: CallToolResult) -> list[tuple[str, str]]:
    """(mime type, base64 data) of each image in the result."""
    out: list[tuple[str, str]] = []
    for block in result.content:
        if isinstance(block, ImageContent):
            out.append((block.mime_type, block.data))
        elif isinstance(block, EmbeddedResource) and isinstance(
            block.resource, BlobResourceContents
        ):
            mime = block.resource.mime_type or ""
            if mime.startswith("image/"):
                out.append((mime, block.resource.blob))
    return out


def save_images(result: CallToolResult, workspace: Path) -> list[str]:
    """Save the result's images; returns their paths relative to `workspace`
    (e.g. "reports/images/3f2a….png"). Unknown types, bad data and oversized images are skipped."""
    saved: list[str] = []
    for mime, data in _blocks(result)[:MAX_IMAGES]:
        ext = EXTENSIONS.get(mime.lower())
        if ext is None:
            continue
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            log.warning("tool_image_bad_data", mime=mime)
            continue
        if not raw or len(raw) > MAX_BYTES:
            continue
        rel = f"reports/images/{hashlib.sha256(raw).hexdigest()[:24]}{ext}"
        path = workspace / rel
        try:
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
        except OSError as exc:
            log.warning("tool_image_not_saved", error=str(exc))
            continue
        saved.append(rel)
    return saved
