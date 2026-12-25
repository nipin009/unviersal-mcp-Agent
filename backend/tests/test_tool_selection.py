from __future__ import annotations

import uuid
from typing import Any

from fakes import FakeHub, ScriptedModel, call
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from nexus.agent.graph import AgentConfig, announces_unfinished_work, build_agent
from nexus.agent.tool_selection import FIND_TOOLS, ToolSelector
from nexus.mcp.config import parse_config
from nexus.mcp.hub import ToolSpec, _hide_params, qualify
from nexus.security.policy import PolicyEngine

TOPICS = ["sql", "browser", "email", "calendar", "files", "search", "notes", "github"]


def spec(server: str, name: str, desc: str) -> ToolSpec:
    return ToolSpec(server, name, qualify(server, name), desc, {"type": "object"}, None)


CATALOGUE = [
    spec("postgres", "execute_sql", "Execute a SQL query against the database"),
    spec("postgres", "list_objects", "List tables and views in a schema"),
    spec("playwright", "browser_navigate", "Navigate the browser to a URL"),
    spec("playwright", "browser_snapshot", "Accessibility snapshot of the current page"),
    spec("playwright", "browser_click", "Click an element on the page"),
    *[spec("filler", f"tool_{i}", f"Unrelated utility number {i} for widgets") for i in range(20)],
]


class TopicEmbeddings(Embeddings):
    """Deterministic fake: one dimension per topic word."""

    def _vec(self, text: str) -> list[float]:
        t = text.lower()
        return [float(t.count(w)) for w in TOPICS] + [0.01]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class BrokenEmbeddings(TopicEmbeddings):
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise ConnectionError("ollama down")


async def test_weak_matches_do_not_fill_the_slots() -> None:
    """With top_k=10, a SQL request still sees only the SQL tools: the rest score far below
    the best match on meaning and share no words with the request."""
    sel = ToolSelector(TopicEmbeddings(), top_k=10, threshold=5, min_tools=1)
    chosen = [s.qualified_name for s in await sel.select(CATALOGUE, "run a sql query")]
    assert chosen == ["postgres__execute_sql"]
    # a request that names two topics keeps both
    both = {s.server for s in await sel.select(CATALOGUE, "sql query, then browser snapshot")}
    assert both == {"postgres", "playwright"}
    # without embeddings there is no measure of "weak": the top_k are kept
    keyword_only = ToolSelector(None, top_k=10, threshold=5)
    assert len(await keyword_only.select(CATALOGUE, "run a sql query")) == 10


async def test_small_catalogue_binds_everything() -> None:
    sel = ToolSelector(TopicEmbeddings(), top_k=2, threshold=50)
    assert len(await sel.select(CATALOGUE, "sql")) == len(CATALOGUE)


async def test_selects_relevant_tools_plus_pinned_and_kept() -> None:
    sel = ToolSelector(TopicEmbeddings(), top_k=2, threshold=5, pinned=["filler__tool_3"])
    chosen = {
        s.qualified_name
        for s in await sel.select(
            CATALOGUE, "run a sql query on the database", keep={"filler__tool_7"}
        )
    }
    assert "postgres__execute_sql" in chosen
    assert {"filler__tool_3", "filler__tool_7"} <= chosen
    assert "playwright__browser_click" not in chosen


async def test_lookup_tools_offered_when_no_tool_matches() -> None:
    """A question no tool matches gets the general lookup tools, not the first tools of the
    catalogue; a request some tool matches does not."""
    lookup = spec("web", "search", "Look things up on the internet")
    catalogue = [*CATALOGUE, lookup]
    # the fake embedding puts word-less requests next to the filler tools: only keywords count
    sel = ToolSelector(TopicEmbeddings(), top_k=4, threshold=5, need_semantic=2.0)
    fallback = {"web__search"}
    chosen = {
        s.qualified_name for s in await sel.select(catalogue, "pm of india", fallback=fallback)
    }
    assert "web__search" in chosen
    sql = await sel.select(catalogue, "run a sql query", fallback=fallback)
    assert "web__search" not in {s.qualified_name for s in sql}
    # mid-conversation: appended to the tools already shown, which keep their order
    shown = [s.qualified_name for s in sql]
    later = await sel.select(
        catalogue, "pm of india", shown=shown, sticky_max=20, fallback=fallback
    )
    assert [s.qualified_name for s in later] == [*shown, "web__search"]


async def test_no_shared_words_means_no_keyword_ranking() -> None:
    """When no tool shares a word with the request, the keyword scores all tie at 0 and the
    order of the catalogue must not decide the ranking: meaning alone does."""
    sel = ToolSelector(TopicEmbeddings(), threshold=5)
    reordered = [*CATALOGUE[5:], *CATALOGUE[:5]]
    ranked = await sel.rank(reordered, "SQL")  # "SQL" in no description word set but meaning
    assert ranked[0].server == "postgres"


async def test_core_tools_follow_their_server() -> None:
    sel = ToolSelector(None, top_k=1, threshold=5)
    core = {"playwright": {"playwright__browser_navigate", "playwright__browser_snapshot"}}
    chosen = {s.qualified_name for s in await sel.select(CATALOGUE, "click the button", core=core)}
    assert chosen == {
        "playwright__browser_click",
        "playwright__browser_navigate",
        "playwright__browser_snapshot",
    }


async def test_server_context_helps_ranking() -> None:
    sel = ToolSelector(None, top_k=1, threshold=5)
    q = "how many orders were refunded"
    ctx = {"postgres": "Sample store schema demo: customers, orders, refunded status"}
    top = (await sel.rank(CATALOGUE, q, ctx))[0]
    assert top.server == "postgres"


async def test_falls_back_to_keywords_when_embeddings_fail() -> None:
    sel = ToolSelector(BrokenEmbeddings(), top_k=1, threshold=5)
    top = (await sel.rank(CATALOGUE, "browser snapshot of the page"))[0]
    assert top.qualified_name == "playwright__browser_snapshot"
    assert sel._embeddings_down_until > 0  # keyword-only for a while, then tries again
    sel._embeddings_down_until = 0.0
    assert (await sel._semantic_scores(["x"], "y")) is None  # tried again (still broken)


async def test_a_hanging_embedding_model_falls_back_to_keywords_quickly() -> None:
    import asyncio
    import time

    class Hanging(TopicEmbeddings):
        async def aembed_query(self, text: str) -> list[float]:
            await asyncio.sleep(30)  # Ollama stuck loading a model
            return []

    sel = ToolSelector(Hanging(), top_k=1, threshold=5, embed_timeout_s=0.05)
    started = time.perf_counter()
    top = (await sel.rank(CATALOGUE, "browser snapshot of the page"))[0]
    assert time.perf_counter() - started < 2
    assert top.qualified_name == "playwright__browser_snapshot"  # by keywords
    assert sel._embeddings_down_until > 0


async def test_tool_descriptions_can_be_embedded_ahead_of_the_first_message() -> None:
    sel = ToolSelector(TopicEmbeddings(), threshold=5)
    await sel.prepare(CATALOGUE)
    assert len(sel._cache) == len(CATALOGUE)
    await ToolSelector(BrokenEmbeddings(), threshold=5).prepare(CATALOGUE)  # never raises


async def test_embeds_in_batches() -> None:
    sizes: list[int] = []

    class Counting(BrokenEmbeddings):
        async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
            sizes.append(len(texts))
            return [[1.0, float(i)] for i, _ in enumerate(texts)]

        async def aembed_query(self, text: str) -> list[float]:
            return [1.0, 0.0]

    emb = Counting()
    sel = ToolSelector(emb, embed_batch=4)
    scores = await sel._semantic_scores([f"tool {i}" for i in range(10)], "q")
    assert scores is not None and len(scores) == 10
    assert sizes == [4, 4, 2]


async def test_find_tools_meta_tool_discovers_and_binds() -> None:
    hub = FakeHub()
    hub._tools.update({s.qualified_name: s for s in CATALOGUE})
    model = ScriptedModel(
        script=[
            AIMessage("", tool_calls=[call(FIND_TOOLS, {"query": "browser click"}, "f1")]),
            AIMessage("", tool_calls=[call("playwright__browser_click", {}, "c1")]),
            AIMessage("clicked"),
        ]
    )
    agent = build_agent(
        model,
        hub,
        PolicyEngine(),
        AgentConfig(),  # type: ignore[arg-type]
        checkpointer=InMemorySaver(),
        selector=ToolSelector(None, top_k=2, threshold=5),
    )
    cfg: dict[str, Any] = {"configurable": {"thread_id": str(uuid.uuid4())}}
    out = await agent.ainvoke(
        {
            "messages": [{"role": "user", "content": "unrelated"}],
            "steps": 0,
            "discovered_tools": [],
        },
        cfg,
    )
    found = next(m for m in out["messages"] if isinstance(m, ToolMessage) and m.name == FIND_TOOLS)
    assert "playwright__browser_click" in str(found.content)
    assert "playwright__browser_click" in out["discovered_tools"]
    # The unannotated click is "destructive" by spec default, so it pauses for approval.
    assert out["__interrupt__"][0].value["requests"][0]["tool"] == "playwright__browser_click"


async def test_continuation_nudge_once_then_stop() -> None:
    hub = FakeHub()
    model = ScriptedModel(
        script=[
            AIMessage("Let me check the database tables first."),
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "tables"}, "c1")]),
            AIMessage("There are 4 tables."),
        ]
    )
    agent = build_agent(
        model,
        hub,
        PolicyEngine(),
        AgentConfig(),  # type: ignore[arg-type]
        checkpointer=InMemorySaver(),
    )
    cfg: dict[str, Any] = {"configurable": {"thread_id": str(uuid.uuid4())}}
    out = await agent.ainvoke(
        {"messages": [{"role": "user", "content": "tables?"}], "steps": 0, "nudges": 0}, cfg
    )
    assert hub.calls == [("demo__lookup", {"q": "tables"})]
    assert out["messages"][-1].content == "There are 4 tables." and out["nudges"] == 1


def test_announces_unfinished_work() -> None:
    assert announces_unfinished_work(AIMessage("I'll call list_objects to see the tables."))
    assert announces_unfinished_work(AIMessage("Next, I will query the orders table"))
    assert not announces_unfinished_work(AIMessage("Here are the results: 42 orders."))
    assert not announces_unfinished_work(AIMessage("Shall I check the database for you?"))
    assert not announces_unfinished_work(AIMessage("Let me know if you need anything else."))
    assert not announces_unfinished_work(
        AIMessage(
            "1. main.ipynb - /Users/me/main.ipynb\n\nLet me know if you'd like me to read one."
        )
    )


def test_hide_params_never_hides_required() -> None:
    schema = {"type": "object", "properties": {"a": {}, "b": {}, "c": {}}, "required": ["a"]}
    assert list(_hide_params(schema, ["a", "b"])["properties"]) == ["a", "c"]


def test_empty_optional_headers_dropped() -> None:
    cfg = parse_config(
        {
            "servers": {
                "c7": {
                    "transport": "http",
                    "url": "https://x/mcp",
                    "headers": {"KEY": "${C7_KEY:-}", "A": "b"},
                }
            }
        },
        env={},
    )[0]
    assert cfg.headers == {"A": "b"} and cfg.available


async def test_the_rewritten_request_ranks_only_when_the_words_match_nothing() -> None:
    sel = ToolSelector(None, top_k=2, threshold=5)
    # the user's words clearly match the SQL tools: the rewrite does not displace them
    chosen = await sel.select(
        CATALOGUE, "run a sql query", alt_query="click the browser button and navigate"
    )
    assert {s.server for s in chosen} == {"postgres"}
    # a follow-up that matches nothing is ranked by its rewrite
    chosen = await sel.select(CATALOGUE, "and then?", alt_query="click the button in the browser")
    assert "playwright__browser_click" in {s.qualified_name for s in chosen}


def test_hide_params_drops_definitions_nothing_uses() -> None:
    schema = {
        "$defs": {
            "Time": {"type": "object", "properties": {"zone": {"$ref": "#/$defs/Zone"}}},
            "Zone": {"type": "string"},
            "Rule": {"type": "object", "properties": {"zone": {"$ref": "#/$defs/Zone"}}},
            "File": {"type": "object"},
        },
        "properties": {
            "at": {"$ref": "#/$defs/Time"},
            "rule": {"$ref": "#/$defs/Rule"},
            "files": {"type": "array", "items": {"$ref": "#/$defs/File"}},
        },
    }
    assert list(_hide_params(schema, ["rule", "files"])["$defs"]) == ["Time", "Zone"]
    assert "$defs" not in _hide_params(schema, ["at", "rule", "files"])
    assert len(schema["$defs"]) == 4  # the server's own schema is left alone
