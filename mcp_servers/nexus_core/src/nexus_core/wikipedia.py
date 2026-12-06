"""Wikipedia through the MediaWiki API: search with article intros, and full articles as plain
text (paged)."""

from __future__ import annotations

import re
from typing import Any

from nexus_core.common import SourceError, get_json, page

_LANG = re.compile(r"^[a-z]{2,3}(-[a-z0-9]{2,8})*$")


def _api(language: str) -> str:
    lang = language.strip().lower()
    if not _LANG.match(lang):
        raise SourceError(f"{language!r} is not a Wikipedia language code such as en, de or hi")
    return f"https://{lang}.wikipedia.org/w/api.php"


async def search(query: str, language: str = "en", limit: int = 5) -> dict[str, Any]:
    """Matching articles, best first, each with its description and opening paragraph."""
    data = await get_json(
        _api(language),
        {
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": limit,
            "prop": "extracts|description|info",
            "exintro": 1,
            "explaintext": 1,
            "exchars": 700,
            "exlimit": limit,
            "inprop": "url",
            "redirects": 1,
            "format": "json",
            "formatversion": 2,
        },
    )
    pages = sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0))
    return {
        "query": query,
        "results": [
            {
                "title": p.get("title"),
                "description": p.get("description", ""),
                "intro": (p.get("extract") or "").strip(),
                "url": p.get("fullurl"),
            }
            for p in pages
        ],
    }


async def article(
    title: str, language: str = "en", start: int = 0, max_chars: int = 12_000
) -> dict[str, Any]:
    """The article's plain text ("== Section ==" headings kept), paged with start/next_start."""
    data = await get_json(
        _api(language),
        {
            "action": "query",
            "titles": title,
            "prop": "extracts|info",
            "explaintext": 1,
            "inprop": "url",
            "redirects": 1,
            "format": "json",
            "formatversion": 2,
        },
    )
    pages = data.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing") or not pages[0].get("extract"):
        raise SourceError(
            f"no Wikipedia article titled {title!r}; use wikipedia_search to find the exact title"
        )
    p = pages[0]
    text = re.sub(r"\n{3,}", "\n\n", p["extract"]).strip()
    return {"title": p.get("title"), "url": p.get("fullurl"), **page(text, start, max_chars)}
