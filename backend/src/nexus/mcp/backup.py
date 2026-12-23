"""Backup tools: when a search or page read fails, get the same thing from another server.

Declared per tool in config/mcp_servers.yaml (`backup:`). The model never sees the backup: it
calls the tool it knows and gets an answer more often, so the prompt (and its cache) is
unchanged. Only read-only tools may stand in, since no approval is asked for them.
"""

from __future__ import annotations

import ipaddress
import json
from typing import Any
from urllib.parse import urlsplit

from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, Field


class BackupConfig(BaseModel):
    tool: str  # qualified name, e.g. "firecrawl__firecrawl_scrape"
    args: dict[str, str] = Field(default_factory=dict)  # backup's argument -> original's
    fixed: dict[str, Any] = Field(default_factory=dict)  # arguments always sent
    # A successful result shorter than this counts as a failure (pages that need JavaScript
    # come back as a bare "<!DOCTYPE html>").
    min_chars: int = 1

    def arguments(self, original: dict[str, Any]) -> dict[str, Any] | None:
        """The backup call's arguments; None when it must not be made."""
        out = dict(self.fixed)
        for theirs, ours in self.args.items():
            value = original.get(ours)
            if not value:
                return None
            if theirs == "url" and not _public_url(str(value)):
                return None
            out[theirs] = value
        return out


def _public_url(url: str) -> bool:
    """Whether an address may be sent to an outside service: not one on this machine or
    network, nor one carrying a password."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host and not host.endswith((".local", ".internal", ".lan", ".localhost"))


def readable(result: CallToolResult, text: str) -> CallToolResult | None:
    """The backup's result as plain text for the model; None when it holds nothing useful.
    Firecrawl answers with JSON: a page's `markdown`, or search hits under `web`."""
    if result.is_error or not text.strip():
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return result
    if not isinstance(data, dict):
        return result
    if isinstance(data.get("data"), dict):
        data = data["data"]
    if "markdown" in data:
        status = (data.get("metadata") or {}).get("statusCode")
        if isinstance(status, int) and status >= 400:
            return None
        return _text(str(data["markdown"] or ""))
    if isinstance(data.get("web"), list):
        hits = [h for h in data["web"] if isinstance(h, dict) and h.get("url")]
        return _text(
            "\n\n".join(
                f"Title: {h.get('title') or ''}\nDescription: {h.get('description') or ''}\n"
                f"URL: {h['url']}"
                for h in hits
            )
        )
    return result


def _text(text: str) -> CallToolResult | None:
    if not text.strip():
        return None
    return CallToolResult(content=[TextContent(type="text", text=text)])
