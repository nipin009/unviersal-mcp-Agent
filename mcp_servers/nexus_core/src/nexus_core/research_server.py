"""research: reference sources that need no account or key — Wikipedia, arXiv and YouTube
transcripts. Every tool only reads public data."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from nexus_core import __version__, papers, wikipedia, youtube
from nexus_core.common import READ_WEB, SourceError, run

mcp = MCPServer(
    name="research",
    version=__version__,
    instructions=(
        "Reference sources: Wikipedia (encyclopedic facts, any language), research papers "
        "(arXiv and OpenAlex) and YouTube transcripts (what a video says). Prefer them to "
        "general web search for those, and cite the article, paper or video URL in the answer."
    ),
)

Lang = Annotated[str, Field(description="Wikipedia language code: en, de, fr, hi, ...")]


@mcp.tool(annotations=READ_WEB)
async def wikipedia_search(
    query: Annotated[str, Field(min_length=1, description="Topic, name or question")],
    language: Lang = "en",
    limit: Annotated[int, Field(ge=1, le=10)] = 5,
) -> dict[str, Any]:
    """Search Wikipedia. Returns the best-matching articles, each with its title, short
    description, opening paragraph and URL: often enough to answer directly. Read a whole
    article with wikipedia_article."""
    try:
        return await wikipedia.search(query, language, limit)
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_WEB)
async def wikipedia_article(
    title: Annotated[str, Field(min_length=1, description="Exact article title")],
    language: Lang = "en",
    start: Annotated[int, Field(ge=0, description="Offset for paging long articles")] = 0,
    max_chars: Annotated[int, Field(ge=1000, le=50_000)] = 12_000,
) -> dict[str, Any]:
    """Read a Wikipedia article as plain text with its section headings. Long articles are
    paged: call again with start=next_start to continue."""
    try:
        return await wikipedia.article(title, language, start, max_chars)
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_WEB)
async def paper_search(
    query: Annotated[
        str,
        Field(
            min_length=1, description="Keywords or a paper title, or an arXiv id like 1706.03762"
        ),
    ],
    max_results: Annotated[int, Field(ge=1, le=20)] = 5,
    sort_by: Annotated[
        Literal["relevance", "newest"],
        Field(
            description="'relevance' (default) to find a paper or a topic; 'newest' only when "
            "the user asks for recent papers (limits results to the last two years)"
        ),
    ] = "relevance",
) -> dict[str, Any]:
    """Search research papers (arXiv preprints and published papers). Returns each paper's id
    (arXiv id or DOI), title, authors, date, venue, abstract, and its page and PDF URLs. Read
    a paper's full text with fetch_url on its URL."""
    try:
        return await papers.search(query, max_results, sort_by)
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_WEB)
async def youtube_transcript(
    video: Annotated[str, Field(description="YouTube URL or 11-character video id")],
    language: Annotated[str, Field(description="Preferred caption language code")] = "en",
    start: Annotated[int, Field(ge=0, description="Offset for paging long transcripts")] = 0,
    max_chars: Annotated[int, Field(ge=1000, le=50_000)] = 15_000,
) -> dict[str, Any]:
    """Get what is said in a YouTube video: its transcript (captions), with a [m:ss]
    timestamp about every minute. Use it to summarize, quote or answer questions about a video.
    Long transcripts are paged: call again with start=next_start."""
    try:
        return await youtube.transcript(video, language, start, max_chars)
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


def main() -> None:
    run(mcp, port=8766)


if __name__ == "__main__":
    main()
