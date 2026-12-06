"""Research paper search: arXiv first, OpenAlex when arXiv is unavailable.

arXiv's export API is free but, since 2026, often answers 429 ("rate exceeded") to everyone
regardless of request rate. Then the search goes to OpenAlex at once (a catalogue of 250M+
works that includes arXiv preprints) and skips arXiv for a few minutes rather than waiting.
OpenAlex works without a key on a small shared daily budget; OPENALEX_API_KEY (free at
openalex.org/settings/api) gives a larger one.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import time
from typing import Any, Literal

import anyio
from defusedxml import ElementTree

from nexus_core.common import SourceError, get, get_json

ARXIV_API = "https://export.arxiv.org/api/query"
OPENALEX_API = "https://api.openalex.org/works"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
ARXIV_ID = re.compile(
    r"^(?:arxiv:)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)$", re.I
)
# arXiv's search drops these words, and an AND query containing one then matches nothing.
STOPWORDS = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "such",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
        "all",
        "about",
        "paper",
        "papers",
    ]
)
MIN_INTERVAL_S = 3.0  # arXiv asks for at most one request every 3 seconds
RECENT_YEARS = 2  # "newest" = the most relevant papers from the last two years
BACKOFF_S = 300.0  # after a refusal, use OpenAlex only for this long
ARXIV_TIMEOUT_S = 8.0  # a slow arXiv is treated like a refusing one

Sort = Literal["relevance", "newest"]


class _ArxivBusy(Exception):
    pass


_lock = anyio.Lock()
_last = 0.0
_busy_until = 0.0


async def search(query: str, max_results: int = 5, sort_by: Sort = "relevance") -> dict[str, Any]:
    """Papers matching a free-text query, or one paper by its arXiv id (e.g. 1706.03762)."""
    query = query.strip()
    note = None
    if time.monotonic() >= _busy_until:
        try:
            return {
                "query": query,
                "source": "arXiv",
                "results": await _arxiv(query, max_results, sort_by),
            }
        except _ArxivBusy:
            note = "arXiv is rate-limiting requests right now, so these results are from OpenAlex"
    results = await _openalex(query, max_results, sort_by)
    out: dict[str, Any] = {"query": query, "source": "OpenAlex", "results": results}
    if note:
        out["note"] = note
    return out


# --------------------------------------------------------------------------- arXiv
def build_queries(query: str) -> list[str]:
    """arXiv search expressions to try in order: the query as a title phrase (arXiv's relevance
    ranking does not put an exact title first, so a named paper is looked up this way), then
    every meaningful word anywhere in the paper."""
    attempts = []
    phrase = " ".join(re.findall(r"[\w\-]+", query))
    if phrase:
        attempts.append(f'ti:"{phrase}"')
    words = [w for w in re.findall(r"[\w\-]+", query.lower()) if w not in STOPWORDS]
    if words:
        attempts.append(" AND ".join(f"all:{w}" for w in words[:12]))
    return attempts


async def _arxiv(query: str, max_results: int, sort_by: Sort) -> list[dict[str, Any]]:
    match = ARXIV_ID.match(query)
    if match:
        return await _arxiv_fetch({"id_list": match.group(1), "max_results": 1})
    sort = "relevance" if sort_by == "relevance" else "submittedDate"
    for expression in build_queries(query):
        if sort_by == "newest":
            since = dt.date.today().year - RECENT_YEARS + 1
            expression = f"({expression}) AND submittedDate:[{since}01010000 TO 300001010000]"
        params = {
            "search_query": expression,
            "max_results": max_results,
            "sortBy": sort,
            "sortOrder": "descending",
        }
        papers = await _arxiv_fetch(params)
        if papers:
            return papers
    return []


async def _arxiv_fetch(params: dict[str, Any]) -> list[dict[str, Any]]:
    global _last, _busy_until
    async with _lock:  # one request at a time, spaced out
        await anyio.sleep(max(0.0, _last + MIN_INTERVAL_S - time.monotonic()))
        _last = time.monotonic()
        try:
            resp = await get(ARXIV_API, params, timeout=ARXIV_TIMEOUT_S)
        except SourceError as exc:
            _busy_until = time.monotonic() + BACKOFF_S
            raise _ArxivBusy(str(exc)) from exc
    try:
        root = ElementTree.fromstring(resp.content)
    except ElementTree.ParseError as exc:
        raise _ArxivBusy("unreadable response") from exc
    return [
        _arxiv_paper(e) for e in root.findall("a:entry", NS) if e.find("a:title", NS) is not None
    ]


def _text(entry: Any, path: str) -> str:
    node = entry.find(path, NS)
    return " ".join((node.text or "").split()) if node is not None else ""


def _arxiv_paper(entry: Any) -> dict[str, Any]:
    abs_url = _text(entry, "a:id")
    paper_id = abs_url.rsplit("/abs/", 1)[-1]
    authors = [_text(a, "a:name") for a in entry.findall("a:author", NS)]
    category = entry.find("arxiv:primary_category", NS)
    return {
        "id": f"arXiv:{paper_id}",
        "title": _text(entry, "a:title"),
        "authors": _authors(authors),
        "published": _text(entry, "a:published")[:10],
        "venue": f"arXiv ({category.get('term')})" if category is not None else "arXiv",
        "abstract": _text(entry, "a:summary")[:1500],
        "url": abs_url.replace("http://", "https://"),
        "pdf_url": f"https://arxiv.org/pdf/{paper_id}",
    }


# --------------------------------------------------------------------------- OpenAlex
_FIELDS = (
    "id,doi,display_name,publication_date,authorships,primary_location,best_oa_location,"
    "cited_by_count,abstract_inverted_index"
)


async def _openalex(query: str, max_results: int, sort_by: Sort) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"per_page": max_results, "select": _FIELDS}
    match = ARXIV_ID.match(query)
    if match:  # arXiv papers carry DOIs 10.48550/arXiv.<id>
        arxiv_id = re.sub(r"v\d+$", "", match.group(1))
        params["filter"] = f"doi:10.48550/arxiv.{arxiv_id}"
    else:
        params["search"] = query
        if sort_by == "newest":  # relevance order still, among recent papers only
            since = dt.date.today().year - RECENT_YEARS + 1
            params["filter"] = f"from_publication_date:{since}-01-01"
    key = os.environ.get("OPENALEX_API_KEY")
    if key:
        params["api_key"] = key
    try:
        data = await get_json(OPENALEX_API, params)
    except SourceError as exc:
        raise SourceError(
            f"paper search is unavailable: arXiv and OpenAlex both refused ({exc})"
        ) from exc
    return [_openalex_paper(w) for w in data.get("results", [])]


def _openalex_paper(w: dict[str, Any]) -> dict[str, Any]:
    doi = (w.get("doi") or "").removeprefix("https://doi.org/")
    arxiv_match = re.match(r"10\.48550/arxiv\.(.+)$", doi, re.I)
    location = w.get("primary_location") or {}
    source = location.get("source") or {}
    oa = w.get("best_oa_location") or {}
    ident: str
    url: str | None
    pdf: str | None
    if arxiv_match:
        aid = arxiv_match.group(1)
        ident, url, pdf = (
            f"arXiv:{aid}",
            f"https://arxiv.org/abs/{aid}",
            f"https://arxiv.org/pdf/{aid}",
        )
    else:
        ident = f"doi:{doi}" if doi else str(w.get("id", "")).rsplit("/", 1)[-1]
        url = location.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else w.get("id"))
        pdf = oa.get("pdf_url")
    return {
        "id": ident,
        "title": w.get("display_name"),
        "authors": _authors(
            [a.get("author", {}).get("display_name", "") for a in w.get("authorships") or []]
        ),
        "published": w.get("publication_date"),
        "venue": source.get("display_name"),
        "citations": w.get("cited_by_count"),
        "abstract": _abstract(w.get("abstract_inverted_index"))[:1500],
        "url": url,
        "pdf_url": pdf,
    }


def _abstract(inverted: dict[str, list[int]] | None) -> str:
    """OpenAlex ships abstracts as word -> positions; put the words back in order."""
    if not inverted:
        return ""
    positions = {p: word for word, ps in inverted.items() for p in ps}
    return " ".join(positions[i] for i in sorted(positions))


def _authors(names: list[str]) -> list[str]:
    names = [n for n in names if n]
    return names[:10] + (["et al."] if len(names) > 10 else [])
