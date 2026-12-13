from __future__ import annotations

from typing import Any

from nexus.documents.library import Hit
from nexus.documents.tools import DocumentTools
from nexus.mcp.local import ToolContext, tool_context


class FakeLibrary:
    def __init__(self) -> None:
        self.searched: list[list[str] | None] = []

    async def resolve(self, user_id: str | None, ref: str) -> None:
        return None  # no document has that name

    async def catalog(self, user_id: str | None, thread_id: str | None = None) -> list[Any]:
        return []

    async def search(
        self, user_id: str | None, query: str, ids: list[str] | None, k: int
    ) -> list[Hit]:
        self.searched.append(ids)
        return [Hit("d1", "orion-handbook.pdf", 4, 4, "Meals: 60 USD a day.", 0.9, parts=9)]


async def test_an_unknown_document_name_searches_everything() -> None:
    """ "Orion Labs handbook" for orion-handbook.pdf: an error made qwen3:8b give up."""
    library = FakeLibrary()
    tools = DocumentTools(library)  # type: ignore[arg-type]
    tool_context.set(ToolContext("u1", None))
    result = await tools.call(
        "search", {"query": "meal allowance", "document": "Orion Labs handbook"}
    )
    text = result.content[0].text  # type: ignore[union-attr]
    assert not result.is_error
    assert "No document is named 'Orion Labs handbook'; searched all of" in text
    assert "60 USD" in text and "[orion-handbook.pdf, p. 4]" in text
    assert library.searched == [None]  # every document
