"""End-to-end task evals against the real stack (model + MCP servers), auto-approving actions.

Each task has a request and a checker that verifies the outcome from ground truth: the final
answer and/or side effects (files written, notes saved). Ground truth comes from the demo
database at run time, so the evals stay correct if the seed changes.

    uv run nexus eval                       # current settings
    uv run nexus eval --planner off --repeat 2
    uv run nexus eval --reflect --only sql_revenue,report_file
"""

from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from nexus.config import Settings
from nexus.db.pool import create_pool
from nexus.documents.library import DocumentLibrary
from nexus.runtime import Runtime, open_document_library, open_runtime

Check = Callable[["Outcome", "Truth"], Awaitable[list[str]]]  # returns failure reasons


@dataclass
class Outcome:
    answer: str
    tools: list[str]
    tool_errors: int
    steps: int
    seconds: float
    trace: list[str] = field(default_factory=list)


@dataclass
class Truth:
    settings: Settings
    db: dict[str, Any]
    workspace: Path


@dataclass
class Task:
    name: str
    request: str
    check: Check
    tags: list[str] = field(default_factory=list)


def _num(text: str) -> str:
    return text.replace(",", "").replace("\u202f", "")


def _has(answer: str, *needles: str) -> list[str]:
    a = _num(answer).lower()
    return [f"answer lacks {n!r}" for n in needles if n.lower() not in a]


async def _check_sql_revenue(o: Outcome, t: Truth) -> list[str]:
    top = t.db["top_categories"]
    return _has(o.answer, *[f"{name}" for name, _ in top], *[str(int(v)) for _, v in top])


async def _check_customers(o: Outcome, t: Truth) -> list[str]:
    return _has(o.answer, str(t.db["customers"]), t.db["top_country"])


async def _check_time(o: Outcome, t: Truth) -> list[str]:
    return [] if re.search(r"\b14\b", o.answer) else ["answer lacks the 14 hour difference"]


async def _check_report_file(o: Outcome, t: Truth) -> list[str]:
    path = t.workspace / "eval" / "products.md"
    if not path.exists():
        return [f"{path} was not written"]
    text = path.read_text().lower()
    missing = [c for c in t.db["categories"] if c not in text]
    errs = [f"file lacks categories {missing}"] if missing else []
    if str(t.db["products"]) not in text:
        errs.append(f"file lacks product count {t.db['products']}")
    return errs


async def _check_note(o: Outcome, t: Truth) -> list[str]:
    with psycopg.connect(t.settings.database_url) as conn:
        row = conn.execute(
            "SELECT title, content FROM nexus_core.notes WHERE title ILIKE %s "
            "ORDER BY updated_at DESC LIMIT 1",
            ("%order status%",),
        ).fetchone()
    if row is None:
        return ["no note titled like 'order status' saved"]
    body = _num(str(row[1]))
    return [f"note lacks {s}={n}" for s, n in t.db["statuses"].items() if str(n) not in body]


async def _check_pdf(o: Outcome, t: Truth) -> list[str]:
    errs = _has(o.answer, "60")
    if not any(x.startswith("documents__") for x in o.tools):
        errs.append("did not use the documents tools")
    return errs


async def _check_web(o: Outcome, t: Truth) -> list[str]:
    errs = _has(o.answer, "python.org")
    if not any(x.startswith("web-search__") for x in o.tools):
        errs.append("did not use web search")
    return errs


async def _check_docs(o: Outcome, t: Truth) -> list[str]:
    errs = _has(o.answer, "APIRouter", "include_router")
    if not any(x.startswith("context7__") for x in o.tools):
        errs.append("did not use Context7")
    return errs


async def _check_browser(o: Outcome, t: Truth) -> list[str]:
    errs = _has(o.answer, "iana.org")
    if not any(x.startswith("playwright__") for x in o.tools):
        errs.append("did not use the browser")
    return errs


TASKS = [
    Task(
        "sql_revenue",
        "In the demo store database, which 3 product categories generated the most revenue in "
        "2026, excluding refunded orders? Give the exact revenue numbers.",
        _check_sql_revenue,
        ["postgres"],
    ),
    Task(
        "customers_country",
        "How many customers does the demo store have, and which country has the most customers?",
        _check_customers,
        ["postgres"],
    ),
    Task(
        "time_difference",
        "What time is it right now in Tokyo and in New York, and how many hours apart are they?",
        _check_time,
        ["nexus-core"],
    ),
    Task(
        "report_file",
        "Look up how many products the demo store sells and which categories they belong to, "
        "then write a short markdown report with the product count and the list of categories "
        "to the file eval/products.md in my workspace.",
        _check_report_file,
        ["postgres", "filesystem", "multi-step"],
    ),
    Task(
        "status_note",
        "Count the demo store's orders by status, and then save the counts as a note titled "
        "'Order status counts'.",
        _check_note,
        ["postgres", "nexus-core", "multi-step"],
    ),
    Task(
        "pdf_lookup",
        "In my uploaded Orion Labs handbook, what is the daily meal allowance when travelling "
        "in North America?",
        _check_pdf,
        ["documents"],
    ),
    Task(
        "web_lookup",
        "Search the web for the official website of the Python Software Foundation and give me "
        "its URL.",
        _check_web,
        ["web-search", "network"],
    ),
    Task(
        "library_docs",
        "Using the up-to-date library documentation tool, find out how to split a FastAPI app "
        "into several files with routers. Name the class and the method used to add it to the "
        "app.",
        _check_docs,
        ["context7", "network"],
    ),
    Task(
        "browser_link",
        "Use the browser to open https://example.com and tell me the URL its only link points to.",
        _check_browser,
        ["playwright"],
    ),
]


def ground_truth(settings: Settings) -> dict[str, Any]:
    with psycopg.connect(settings.database_url) as conn:
        top = conn.execute(
            "SELECT p.category, sum(oi.quantity * oi.unit_price) FROM demo.order_items oi "
            "JOIN demo.orders o ON o.id = oi.order_id JOIN demo.products p ON p.id = oi.product_id "
            "WHERE o.status <> 'refunded' AND o.ordered_at >= '2026-01-01' "
            "AND o.ordered_at < '2027-01-01' GROUP BY 1 ORDER BY 2 DESC LIMIT 3"
        ).fetchall()
        customers = conn.execute("SELECT count(*) FROM demo.customers").fetchone()
        country = conn.execute(
            "SELECT country FROM demo.customers GROUP BY 1 ORDER BY count(*) DESC LIMIT 1"
        ).fetchone()
        cats = conn.execute("SELECT DISTINCT category FROM demo.products ORDER BY 1").fetchall()
        products = conn.execute("SELECT count(*) FROM demo.products").fetchone()
        statuses = conn.execute(
            "SELECT status, count(*) FROM demo.orders GROUP BY 1 ORDER BY 1"
        ).fetchall()
    assert customers and country and products
    return {
        "top_categories": [(r[0], r[1]) for r in top],
        "customers": customers[0],
        "top_country": country[0],
        "categories": [r[0] for r in cats],
        "products": products[0],
        "statuses": {r[0]: r[1] for r in statuses},
    }


def _reset_side_effects(settings: Settings) -> None:
    shutil.rmtree(settings.workspace_dir / "eval", ignore_errors=True)
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("DELETE FROM nexus_core.notes WHERE title ILIKE '%order status%'")


async def run_task(rt: Runtime, task: Task) -> Outcome:
    thread: RunnableConfig = {
        "configurable": {"thread_id": str(uuid.uuid4())},
        "recursion_limit": 200,
    }
    started = time.perf_counter()
    inp: Any = rt.new_turn(task.request)
    while True:
        await rt.agent.ainvoke(inp, thread)
        state = await rt.agent.aget_state(thread)
        if not state.interrupts:
            break
        requests = state.interrupts[0].value["requests"]
        inp = Command(resume={r["tool_call_id"]: {"decision": "approve"} for r in requests})
    messages = state.values["messages"]
    answer = next(
        (str(m.content) for m in reversed(messages) if isinstance(m, AIMessage) and m.content), ""
    )
    return Outcome(
        answer=answer,
        tools=[c["name"] for m in messages if isinstance(m, AIMessage) for c in m.tool_calls],
        tool_errors=sum(1 for m in messages if isinstance(m, ToolMessage) and m.status == "error"),
        steps=state.values.get("steps", 0),
        seconds=time.perf_counter() - started,
        trace=_trace(messages),
    )


def _trace(messages: list[Any]) -> list[str]:
    out = []
    for m in messages:
        if isinstance(m, AIMessage):
            out += [
                f"CALL {c['name']} {json.dumps(c['args'], default=str)[:300]}" for c in m.tool_calls
            ]
        elif isinstance(m, ToolMessage):
            out.append(f"  -> {m.status}: {str(m.content)[:200]}")
    return out


async def run_evals(
    settings: Settings, only: list[str] | None = None, repeat: int = 1
) -> list[dict[str, Any]]:
    tasks = [t for t in TASKS if not only or t.name in only]
    truth = Truth(settings, ground_truth(settings), settings.workspace_dir)
    results = []
    pool = create_pool(settings.database_url)
    await pool.open()
    documents = open_document_library(pool, settings)
    if documents is not None and any("documents" in t.tags for t in tasks):
        await _load_eval_documents(documents)
    async with open_runtime(settings, checkpointer=InMemorySaver(), documents=documents) as rt:
        for task in tasks:
            for i in range(repeat):
                _reset_side_effects(settings)
                try:
                    outcome = await run_task(rt, task)
                    failures = await task.check(outcome, truth)
                except Exception as exc:
                    outcome = Outcome(f"{type(exc).__name__}: {exc}", [], 0, 0, 0.0)
                    failures = [f"crashed: {type(exc).__name__}"]
                results.append(
                    {
                        "task": task.name,
                        "run": i + 1,
                        "passed": not failures,
                        "failures": failures,
                        "steps": outcome.steps,
                        "tool_calls": len(outcome.tools),
                        "tool_errors": outcome.tool_errors,
                        "seconds": round(outcome.seconds, 1),
                        "answer": outcome.answer[:300],
                        "trace": outcome.trace,
                    }
                )
    _reset_side_effects(settings)
    await _drop_eval_documents(pool)
    await pool.close()
    return results


EVAL_PDF = Path(__file__).resolve().parents[3] / "frontend/e2e/fixtures/orion-handbook.pdf"


async def _load_eval_documents(documents: DocumentLibrary) -> None:
    """The local operator's (user_id NULL) copy of the handbook, not attached to a thread."""
    await _drop_eval_documents(documents.pool)
    doc = await documents.create(None, None, "eval-orion-handbook.pdf", EVAL_PDF.read_bytes())
    await documents.drain()
    ready = await documents.get(None, doc.id)
    if ready is None or ready.status != "ready":
        raise RuntimeError(f"eval document failed: {ready and ready.error}")


async def _drop_eval_documents(pool: Any) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "DELETE FROM documents WHERE user_id IS NULL AND filename LIKE 'eval-%%'"
        )
