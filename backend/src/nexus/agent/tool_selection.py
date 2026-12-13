"""Choose which tools to show the model on each step.

With many MCP servers connected, sending every tool definition on every call wastes context
(Playwright alone is ~5k tokens) and confuses smaller models. The selector ranks tools by
semantic similarity to the request (embeddings, cached per tool) with a keyword fallback when
no embedding model is reachable. Of the top_k best, only clearly relevant ones are shown (see
`relevant`): weak matches that merely fill the slots make the prompt longer and pull small
models off course. It always keeps:
  * pinned tools (cheap, broadly useful, e.g. the clock),
  * tools already used in the current turn (so a multi-step plan keeps its tools),
  * tools the model discovered via the `find_tools` meta-tool.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from langchain_core.embeddings import Embeddings

from nexus.mcp.hub import ToolSpec
from nexus.observability.logging import get_logger

log = get_logger(__name__)

FIND_TOOLS = "find_tools"
RRF_K = 20  # reciprocal-rank-fusion constant (smaller = trust top ranks more)
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "for",
        "from",
        "get",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "please",
        "show",
        "the",
        "this",
        "to",
        "use",
        "using",
        "what",
        "when",
        "with",
        "you",
        "your",
    ]
)


def tool_text(spec: ToolSpec, server_context: str = "") -> str:
    """Searchable text: tool name + description, plus the operator's server description
    (which often names the domain, e.g. "the demo schema holds customers and orders")."""
    name = spec.name.replace("_", " ").replace("-", " ")
    text = f"{spec.server}: {name}. {spec.title or ''} {spec.description}"[:1200]
    return f"{text}\nServer: {server_context[:400]}" if server_context else text


def _tokens(text: str) -> list[str]:
    return [_singular(w) for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1]


def _singular(word: str) -> str:
    """Crude plural folding, so "mails" meets "mail" and "files" meets "file" (applied to both
    the request and the tool text, so imperfect stems still match each other)."""
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


@dataclass(frozen=True)
class Ranked:
    spec: ToolSpec
    keyword: float
    semantic: float | None  # None when no embedding model is reachable


@dataclass
class ToolSelector:
    embeddings: Embeddings | None
    top_k: int = 12
    threshold: int = 20  # bind everything when the catalogue is this small
    pinned: list[str] = field(default_factory=list)
    sticky_add: int = 5  # best matches a kept tool set must contain (see select)
    # A ranked tool is shown when its meaning is close to the best match's, or it shares the
    # request's words almost as well as the best keyword match; the first min_tools always are.
    semantic_margin: float = 0.06
    keyword_share: float = 0.5
    min_tools: int = 3
    # A request "clearly needs" a tool when some tool shares its words this well, or is this
    # close in meaning. Small talk and follow-ups ("thanks!", "and in London?") score below
    # (measured with nomic-embed-text: ~0.49-0.58 vs >= 0.64 for real requests), and then the
    # tool list of the conversation is left exactly as it is.
    need_keyword: float = 1.0
    need_semantic: float = 0.62
    need_covered: int = 2  # the list is kept when it already holds this many best matches
    _cache: dict[str, list[float]] = field(default_factory=dict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # After an embedding failure, rank by keywords alone for this long, then try again.
    retry_after_s: float = 60.0
    embed_batch: int = 32  # texts per embedding request (one huge request can crash Ollama)
    # One embedding request normally takes well under a second; when Ollama is stuck (loading
    # under memory pressure) a request waited ~50 s before failing, holding up the reply.
    embed_timeout_s: float = 10.0
    _embeddings_down_until: float = 0.0

    async def prepare(
        self, specs: Sequence[ToolSpec], context: dict[str, str] | None = None
    ) -> None:
        """Embed the tool descriptions ahead of the first message (at startup: ~8 s for ~230
        tools, otherwise paid by the first reply). Never raises."""
        if self.embeddings is None or not self.active(specs):
            return
        try:
            await self._vectors([tool_text(s, (context or {}).get(s.server, "")) for s in specs])
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:200]
            log.warning("tool_embeddings_prepare_failed", error=error)

    def active(self, specs: Sequence[ToolSpec]) -> bool:
        return len(specs) > self.threshold

    async def select(
        self,
        specs: Sequence[ToolSpec],
        query: str,
        keep: set[str] | None = None,
        context: dict[str, str] | None = None,
        core: dict[str, set[str]] | None = None,
        shown: Sequence[str] = (),
        sticky_max: int = 0,
        fallback: set[str] | None = None,
        force_fallback: bool = False,
        alt_query: str | None = None,
    ) -> list[ToolSpec]:
        """The tools to bind for a request.

        With `shown` (the tools bound on the previous call) and `sticky_max`, the previous set is
        kept as is (same order) unless the request clearly needs a tool it lacks; then the few
        best matches are appended at the end. Tool definitions sit at the start of the prompt
        (in the system message), so any change there makes a local model server read the whole
        conversation again (measured: ~17 s for 7.7k tokens on an M5, against ~0.3 s when the
        list is unchanged). When the merged set would exceed `sticky_max`, a fresh selection
        is made.

        `fallback` (general lookup tools: web search, encyclopedia) is added whenever no tool
        clearly matches the request: "who is the prime minister of india" shares no word with
        any tool and is close in meaning to none (all 0.40-0.51), so the list was the first
        tools of the catalogue (clock, notes) and qwen3:8b answered with the time in India."""
        if not self.active(specs):
            return list(specs)
        keep = (keep or set()) | set(self.pinned)
        scored = await self.rank_scored(specs, query, context)
        if alt_query and not self.clear_need(scored):
            # The request rewritten to stand alone ranks the tools only when the user's own
            # words match none clearly ("and of canada?", "pm of us"): when they do, they are
            # the better signal ("In my uploaded handbook ..." ranks the documents tools; its
            # rewrite "Find the meal allowance for traveling in North America ..." ranked
            # maps, calendar and notes instead).
            scored = await self.rank_scored(specs, alt_query, context)
        ranked = self.relevant(scored)
        by_name = {s.qualified_name: s for s in specs}
        need = self.clear_need(scored)
        wants_lookup = force_fallback or not need
        lookup = {n for n in fallback or set() if n in by_name} if wants_lookup else set()

        def with_core(names: set[str]) -> set[str]:
            for server in {by_name[n].server for n in names if n in by_name}:
                names |= (core or {}).get(server, set())
            return names

        base = [n for n in shown if n in by_name]
        if sticky_max and base:
            best = [s.qualified_name for s in ranked[: self.need_covered]]
            wanted: set[str] = set()
            if need and any(n not in base for n in best):
                wanted = with_core({s.qualified_name for s in ranked[: self.sticky_add]})
            needed = wanted | keep | lookup
            new = [s.qualified_name for s in specs if s.qualified_name in needed - set(base)]
            if len(base) + len(new) <= sticky_max:
                return [by_name[n] for n in [*base, *new]]
        # The weak best matches stay: "how many customers does the demo store have" matches the
        # database tools only weakly (no clear need), yet they are the right ones.
        chosen = with_core({s.qualified_name for s in ranked[: self.top_k]} | keep | lookup)
        return [s for s in specs if s.qualified_name in chosen]

    async def rank(
        self, specs: Sequence[ToolSpec], query: str, context: dict[str, str] | None = None
    ) -> list[ToolSpec]:
        """Hybrid ranking: reciprocal-rank fusion of semantic and keyword rankings (each
        catches cases the other misses); keyword-only when embeddings are unavailable."""
        return [r.spec for r in await self.rank_scored(specs, query, context)]

    async def rank_scored(
        self, specs: Sequence[ToolSpec], query: str, context: dict[str, str] | None = None
    ) -> list[Ranked]:
        texts = [tool_text(s, (context or {}).get(s.server, "")) for s in specs]
        keyword = self._keyword_scores(texts, specs, query)
        semantic = await self._semantic_scores(texts, query)
        fused = [0.0] * len(specs)
        for scores in (keyword, semantic):
            if scores is None or not any(scores):
                continue  # all tied (no tool shares a word): ranking by catalogue order is noise
            order = sorted(range(len(specs)), key=lambda i: scores[i], reverse=True)
            for rank, i in enumerate(order):
                fused[i] += 1.0 / (RRF_K + rank)
        order = sorted(range(len(specs)), key=lambda i: fused[i], reverse=True)
        return [
            Ranked(specs[i], keyword[i], semantic[i] if semantic is not None else None)
            for i in order
        ]

    def clear_need(self, ranked: Sequence[Ranked]) -> bool:
        """Whether the request names something a tool does (see need_keyword/need_semantic)."""
        if any(r.keyword >= self.need_keyword for r in ranked):
            return True
        return any(r.semantic is not None and r.semantic >= self.need_semantic for r in ranked)

    def clear_matches(self, ranked: Sequence[Ranked]) -> set[str]:
        """Tools that clearly match the request (the thresholds of clear_need)."""
        return {
            r.spec.qualified_name
            for r in ranked
            if r.keyword >= self.need_keyword
            or (r.semantic is not None and r.semantic >= self.need_semantic)
        }

    def relevant(self, ranked: Sequence[Ranked]) -> list[ToolSpec]:
        """The top_k best, minus weak matches. Without embeddings there is no reliable measure
        of "weak", so the top_k are kept as they are."""
        best = ranked[: self.top_k]
        sems = [r.semantic for r in ranked if r.semantic is not None]
        if not sems:
            return [r.spec for r in best]
        top_sem = max(sems)
        top_kw = max(r.keyword for r in ranked)
        return [
            r.spec
            for i, r in enumerate(best)
            if i < self.min_tools
            or (r.semantic is not None and r.semantic >= top_sem - self.semantic_margin)
            or (top_kw > 0 and r.keyword >= self.keyword_share * top_kw)
        ]

    # ------------------------------------------------------------------ scoring
    async def _semantic_scores(self, texts: Sequence[str], query: str) -> list[float] | None:
        if self.embeddings is None or time.monotonic() < self._embeddings_down_until:
            return None
        try:
            vectors = await self._vectors(texts)
            q = await asyncio.wait_for(
                self.embeddings.aembed_query(f"search_query: {query[:2000]}"),
                self.embed_timeout_s,
            )
        except Exception as exc:  # embedding model unavailable: degrade, don't fail the run
            log.warning(
                "tool_embeddings_unavailable", error=str(exc)[:200], retry_in_s=self.retry_after_s
            )
            self._embeddings_down_until = time.monotonic() + self.retry_after_s
            return None
        return [_cosine(q, v) for v in vectors]

    async def _vectors(self, texts: Sequence[str]) -> list[list[float]]:
        assert self.embeddings is not None
        keys = [hashlib.sha1(t.encode()).hexdigest() for t in texts]  # noqa: S324
        async with self._lock:
            missing = [(k, t) for k, t in zip(keys, texts, strict=True) if k not in self._cache]
            for start in range(0, len(missing), self.embed_batch):
                batch = missing[start : start + self.embed_batch]
                vectors = await asyncio.wait_for(
                    self.embeddings.aembed_documents([f"search_document: {t}" for _, t in batch]),
                    self.embed_timeout_s,
                )
                for (k, _), vec in zip(batch, vectors, strict=True):
                    self._cache[k] = vec  # kept even if a later batch fails
            if missing:
                log.info("tool_embeddings_cached", added=len(missing), total=len(self._cache))
        return [self._cache[k] for k in keys]

    @staticmethod
    def _keyword_scores(texts: Sequence[str], specs: Sequence[ToolSpec], query: str) -> list[float]:
        q = set(_tokens(query))
        if not q:
            return [0.0] * len(specs)
        scores = []
        for text, s in zip(texts, specs, strict=True):
            words = set(_tokens(text))
            name_words = set(_tokens(f"{s.server} {s.name}"))
            hits = len(words & q)
            scores.append(hits / (1 + math.log(1 + len(words))) + 1.5 * len(name_words & q))
        return scores


def find_tools_definition() -> dict[str, object]:
    return {
        "type": "function",
        "function": {
            "name": FIND_TOOLS,
            "description": (
                "Search the full catalogue of connected tools. Only a relevant subset of tools "
                "is shown to you; call this when you need a capability you don't see (e.g. "
                "'create github issue', 'browser click', 'run sql'). Found tools become "
                "available on your next step."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What you want to do"},
                },
                "required": ["query"],
            },
        },
    }
