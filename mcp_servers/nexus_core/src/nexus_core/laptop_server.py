"""laptop: find, read, create and edit the user's own files on this computer.

The two tools that write need the user's approval every time (config/policy.yaml); nothing here
deletes, moves or replaces a whole file, and an edited file's old version is kept.

Folders: NEXUS_LAPTOP_DIRS (comma-separated), else ~/Documents, Desktop, Downloads, Pictures,
Movies and Music. Hidden files, Library, dependency folders and files named like keys or
credentials are never listed, read or written (see laptop.py). Meaning search uses an index kept in
NEXUS_LAPTOP_INDEX, built in the background with Ollama's embedding model.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from nexus_core import __version__, laptop
from nexus_core.common import DESTRUCTIVE, READ, WRITE, page, run

ROOTS = laptop.default_roots()
INDEX_PATH = Path(
    os.environ.get("NEXUS_LAPTOP_INDEX") or Path.home() / ".cache" / "nexus" / "laptop.sqlite"
)
BACKUPS = Path(
    os.environ.get("NEXUS_LAPTOP_BACKUPS") or Path.home() / ".cache" / "nexus" / "laptop-backups"
)
# Hugo's own folder (its code, settings and approval rules): never changed from a chat.
PROTECTED = [Path(p).resolve() for p in [os.environ.get("NEXUS_LAPTOP_PROTECTED", "")] if p]
OLLAMA = os.environ.get("NEXUS_OLLAMA_BASE_URL", "http://localhost:11434")
EMBED_MODEL = os.environ.get("NEXUS_EMBEDDING_MODEL", "nomic-embed-text")

mcp = MCPServer(
    name="laptop",
    version=__version__,
    instructions=(
        "The user's own files on this computer: "
        + ", ".join(str(r) for r in ROOTS)
        + ". Call find_files with a few words describing the file (name, topic or contents; "
        "approximate words are fine), then read_file on a path it returns. "
        "create_file makes a new text file, create_folder a folder; edit_file "
        "changes part of one: read it first."
    ),
)
_embed = laptop.ollama_embedder(OLLAMA, EMBED_MODEL)
index = laptop.Index(INDEX_PATH, ROOTS, embed=_embed)
_stop = threading.Event()


def _query_vector(text: str) -> list[float]:
    return _embed([text])[0]


@mcp.tool(annotations=READ)
async def find_files(
    query: Annotated[
        str,
        Field(
            description="What the file is: words from its name, its topic or its contents, "
            "e.g. 'march invoice', 'car insurance policy', 'resume'. Typos are fine."
        ),
    ],
    folder: Annotated[
        str | None, Field(description="Only look inside this folder (absolute path).")
    ] = None,
    limit: Annotated[int, Field(ge=1, le=30)] = 10,
) -> dict[str, Any]:
    """Search files on this computer (the user's laptop, not Google Drive): their Documents,
    Desktop and Downloads folders, Pictures, Movies and Music. Finds documents, PDFs,
    invoices, receipts, resumes, notes, photos and videos by name, contents or meaning, even
    when the words don't match exactly. Searches all those folders at once when no folder is
    given. Returns their paths: tell the user the full path of each file found."""
    import asyncio

    try:
        where = laptop.resolve(folder, ROOTS) if folder else None
        files = await asyncio.to_thread(laptop.search, query, index, _query_vector, where, limit)
    except laptop.LaptopError as exc:
        raise ToolError(str(exc)) from exc
    out: dict[str, Any] = {"files": files}
    if files:  # qwen3:8b answered "main.ipynb has been located" without saying where
        out["note"] = "Tell the user where each file is: its full path."
    else:
        out["note"] = "Nothing matched; try other or fewer words."
    if not index.scanned or index.pending():
        out["note"] = (
            out.get("note", "") + " The search index is still being built, so some files "
            "may be missing."
        ).strip()
    return out


@mcp.tool(annotations=READ)
async def read_file(
    path: Annotated[str, Field(description="Absolute path, as find_files returned it.")],
    start: Annotated[int, Field(ge=0, description="Character to start at (next_start).")] = 0,
    max_chars: Annotated[int, Field(ge=500, le=20000)] = 6000,
) -> dict[str, Any]:
    """Read a file on the user's computer: text and code files, PDF and Word documents. Long
    files come in parts: call again with start=next_start for more."""
    import asyncio

    try:
        p = laptop.resolve(path, ROOTS)
        if p.is_dir():
            raise laptop.LaptopError(f"{p} is a folder: use list_folder")
        text = await asyncio.to_thread(laptop.read_text, p, start + max_chars)
    except laptop.LaptopError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        raise ToolError(f"could not read {Path(path).name}: {type(exc).__name__}") from exc
    return {"path": str(p), **page(text, start, max_chars)}


@mcp.tool(annotations=READ)
async def list_folder(
    path: Annotated[
        str | None, Field(description="Absolute folder path; omit for the top folders.")
    ] = None,
) -> dict[str, Any]:
    """List the files and subfolders of a folder on the user's computer."""
    if not path:
        return {"folders": [str(r) for r in ROOTS]}
    try:
        p = laptop.resolve(path, ROOTS)
        if not p.is_dir():
            raise laptop.LaptopError(f"{p} is a file: use read_file")
        return laptop.folder_listing(p, ROOTS)
    except laptop.LaptopError as exc:
        raise ToolError(str(exc)) from exc
    except OSError as exc:  # macOS keeps some folders to itself (Movies/TV)
        raise ToolError(f"{path} can't be opened: {exc.strerror}") from exc


@mcp.tool(title="Create file", annotations=WRITE)
async def create_file(
    path: Annotated[
        str, Field(description="Full path of the new file, e.g. /Users/me/Desktop/list.txt.")
    ],
    content: Annotated[str, Field(description="The whole text of the file.")],
) -> dict[str, Any]:
    """Create a new text or code file on the user's computer (Desktop, Documents, Downloads...).
    Folders missing from the path are made too, so no create_folder is needed first. Never
    replaces an existing file. The user is asked to approve it: call it directly."""
    try:
        p = laptop.writable(path, ROOTS, PROTECTED)
        laptop.create_file(p, content)
    except laptop.LaptopError as exc:
        raise ToolError(str(exc)) from exc
    return {"created": str(p), "characters": len(content)}


@mcp.tool(title="Create folder", annotations=WRITE)
async def create_folder(
    path: Annotated[
        str, Field(description="Full path of the new folder, e.g. /Users/me/Desktop/Trips.")
    ],
) -> dict[str, Any]:
    """Create a new, empty folder on the user's computer (Desktop, Documents, Downloads...).
    The user is asked to approve it: call it directly."""
    try:
        p = laptop.writable(path, ROOTS, PROTECTED)
        laptop.create_folder(p)
    except laptop.LaptopError as exc:
        raise ToolError(str(exc)) from exc
    return {"created": str(p)}


@mcp.tool(title="Edit file", annotations=DESTRUCTIVE)
async def edit_file(
    path: Annotated[str, Field(description="Full path, as find_files returned it.")],
    old_text: Annotated[
        str,
        Field(description="The text to replace, exactly as read_file shows it, once in the file."),
    ],
    new_text: Annotated[
        str,
        Field(description="What to put there. To add text, repeat old_text with the addition."),
    ],
    replace_all: Annotated[bool, Field(description="Replace it everywhere in the file.")] = False,
) -> dict[str, Any]:
    """Edit an existing text or code file on the user's computer: replaces one piece of text.
    Read the file first. The user is asked to approve it: call it directly."""
    try:
        p = laptop.writable(path, ROOTS, PROTECTED)
        count, copy = laptop.edit_file(p, old_text, new_text, replace_all, BACKUPS)
    except laptop.LaptopError as exc:
        raise ToolError(str(exc)) from exc
    return {"edited": str(p), "places_changed": count, "old_version": str(copy)}


def main() -> None:
    threading.Thread(target=index.run_forever, args=(_stop,), daemon=True).start()
    run(mcp, port=8770)


if __name__ == "__main__":
    main()
