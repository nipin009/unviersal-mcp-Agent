"""Long tool results: cut inside their texts, so the JSON stays whole and no item is lost."""

from __future__ import annotations

import json
from typing import Any

from mcp.types import CallToolResult, TextContent
from nexus.mcp.hub import result_to_text
from nexus.mcp.shorten import shorten


def drive(files: int, snippet: int) -> dict[str, Any]:
    return {
        "files": [
            {
                "id": f"id-{i}",
                "title": f"Document {i}",
                "contentSnippet": "some words\n● " * (snippet // 13),
                "viewUrl": f"https://docs.google.com/document/d/{'x' * 150}{i}/edit",
            }
            for i in range(files)
        ]
    }


def test_every_file_keeps_its_name_and_link() -> None:
    data = drive(files=20, snippet=4000)
    result = CallToolResult(content=[TextContent(type="text", text=json.dumps(data, indent=2))])
    text = result_to_text(result, 30_000)

    assert len(text) <= 30_000
    body, note = text.rsplit("\n", 1)
    files = json.loads(body)["files"]  # still valid JSON
    assert [f["title"] for f in files] == [f["title"] for f in data["files"]]
    assert [f["viewUrl"] for f in files] == [f["viewUrl"] for f in data["files"]]
    assert "more chars]" in files[0]["contentSnippet"] and "shortened" in note


def test_items_are_dropped_only_when_nothing_else_helps() -> None:
    text = shorten(json.dumps(drive(files=200, snippet=4000)), 8_000)
    assert len(text) <= 8_000
    body = text.split("\n")[0]
    kept = json.loads(body)["files"]
    assert 5 < len(kept) < 200 and kept[0]["title"] == "Document 0"
    assert f"only the first {len(kept)} of 200 items" in text


def test_short_spaced_out_and_plain_results() -> None:
    assert shorten('{"a": 1}', 100) == '{"a": 1}'  # fits: untouched
    spaced = json.dumps({"rows": list(range(300))}, indent=8)
    assert json.loads(shorten(spaced, 2_000)) == json.loads(spaced)  # only spaces removed
    assert shorten("x" * 50, 10) == "x" * 10 + "\n…[truncated 40 chars]"
    assert shorten('{"broken": ' + "x" * 500, 100).endswith("chars]")


def test_text_after_the_json_is_kept() -> None:
    text = shorten(json.dumps(drive(5, 4000)) + "\nPage 1 of 3", 6_000)
    assert len(text) <= 6_000 and "\nPage 1 of 3\n" in text
