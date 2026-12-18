"""Images a tool returns are saved for the chat; the model gets a short note instead."""

from __future__ import annotations

import base64
import uuid
from pathlib import Path

import pytest
from fakes import FakeHub, ScriptedModel, call
from fastapi import HTTPException
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from mcp.types import (
    BlobResourceContents,
    CallToolResult,
    EmbeddedResource,
    ImageContent,
    TextContent,
)
from nexus.agent.graph import AgentConfig, build_agent
from nexus.api.file_routes import report_file
from nexus.api.serialize import serialize_message
from nexus.mcp.hub import result_to_text
from nexus.mcp.images import MAX_BYTES, save_images
from nexus.security.policy import PolicyEngine

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"
B64 = base64.b64encode(PNG).decode()


def image(data: str = B64, mime: str = "image/png") -> ImageContent:
    return ImageContent(type="image", data=data, mime_type=mime)


def test_save_images_writes_each_image_once(tmp_path: Path) -> None:
    jpeg = base64.b64encode(b"\xff\xd8jpeg").decode()
    blob = EmbeddedResource(
        type="resource",
        resource=BlobResourceContents(uri="file:///a.webp", mime_type="image/webp", blob=B64),
    )
    text = TextContent(type="text", text="hi")
    result = CallToolResult(content=[text, image(), image(), image(jpeg, "image/jpeg"), blob])
    paths = save_images(result, tmp_path)
    assert len(paths) == 4 and len(set(paths[:2])) == 1  # same bytes: same file
    assert paths[0].startswith("reports/images/") and paths[0].endswith(".png")
    assert paths[2].endswith(".jpg") and paths[3].endswith(".webp")
    assert (tmp_path / paths[0]).read_bytes() == PNG
    # the chat can fetch them
    assert report_file(tmp_path, paths[2]) == (tmp_path / paths[2]).resolve()


def test_save_images_skips_bad_ones(tmp_path: Path) -> None:
    big = base64.b64encode(b"x" * (MAX_BYTES + 1)).decode()
    result = CallToolResult(
        content=[image(mime="image/svg+xml"), image("not base64!"), image(big), image("")]
    )
    assert save_images(result, tmp_path) == []
    assert not (tmp_path / "reports").exists()


def test_model_note_says_image_was_shown() -> None:
    r = CallToolResult(content=[TextContent(type="text", text="map"), image()])
    shown = result_to_text(r, 100, images_shown=True)
    assert shown == "map\n[image: shown to the user in the chat]"
    assert result_to_text(r, 100) == "map\n[image omitted: image/png]"


async def test_tool_image_reaches_the_chat(tmp_path: Path) -> None:
    hub = FakeHub()
    hub.results["demo__lookup"] = CallToolResult(
        content=[TextContent(type="text", text="here"), image()]
    )
    agent = build_agent(
        ScriptedModel(
            script=[AIMessage("", tool_calls=[call("demo__lookup", {}, "c1")]), AIMessage("done")],
            seen=[],
        ),
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(workspace_dir=tmp_path),
        checkpointer=InMemorySaver(),
    )
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    out = await agent.ainvoke({"messages": [{"role": "user", "content": "show"}], "steps": 0}, cfg)
    msg = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    assert "[image: shown to the user in the chat]" in str(msg.content)
    serialized = serialize_message(msg)
    assert serialized is not None
    [path] = serialized["images"]
    assert (tmp_path / path).read_bytes() == PNG


def test_old_tool_messages_have_no_images() -> None:
    msg = ToolMessage("x", tool_call_id="c", name="n", artifact={"structured": None})
    assert serialize_message(msg)["images"] == []  # type: ignore[index]
    with pytest.raises(HTTPException):
        report_file(Path("/nonexistent"), "reports/images/a.png")
