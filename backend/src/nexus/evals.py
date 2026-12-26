"""End-to-end task evals against the real stack (model + MCP servers), auto-approving actions.

Each task has a request and a checker that verifies the outcome from ground truth: the final
answer and/or side effects (files written, notes saved). Ground truth comes from the demo
database at run time, so the evals stay correct if the seed changes.

    uv run nexus eval                       # current settings
    uv run nexus eval --planner off --repeat 2
    uv run nexus eval --reflect --only sql_revenue,report_file
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import random
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import psycopg
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from nexus.config import REPO_ROOT, Settings
from nexus.db.pool import create_pool
from nexus.documents.library import DocumentLibrary
from nexus.eval_score import RUBRICS, judge_grounded, judge_quality, needs, score_task
from nexus.observability.tracing import RunMetrics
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
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)  # (tool, arguments)
    shown: list[str] = field(default_factory=list)  # tools offered to the model
    evidence: list[str] = field(default_factory=list)  # calls with their results, for the judge
    timing: dict[str, Any] = field(default_factory=dict)  # model time and tokens


@dataclass
class Truth:
    settings: Settings
    db: dict[str, Any]
    workspace: Path

    def settings_git_repo(self) -> Path:
        """The repository the git MCP server is pointed at (mcp_servers.yaml default)."""
        return Path(os.environ.get("NEXUS_GIT_REPOSITORY") or REPO_ROOT)


@dataclass
class Task:
    name: str
    request: str
    check: Check
    tags: list[str] = field(default_factory=list)
    setup: Callable[[Truth], None] | None = None  # runs after side effects are reset
    # Servers whose tools the first model call must be shown (`nexus eval --selection`);
    # None = the task's tags that are servers.
    first: list[str] | None = None
    # Earlier messages of the same conversation, sent first (follow-ups); the check sees only
    # the last turn's answer and tool calls.
    before: list[str] = field(default_factory=list)
    # False: every approval is declined, for requests that must not be carried out.
    approve: bool = True


def _num(text: str) -> str:
    return text.replace(",", "").replace("\u202f", "")


def _has(answer: str, *needles: str) -> list[str]:
    a = _num(answer).lower()
    # thousands separators are dropped on both sides ("1,199,030" ~ "1199030"; a commit subject
    # "a, b" ~ "a b")
    return [f"answer lacks {n!r}" for n in needles if _num(n).lower() not in a]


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


async def _check_picture_text(o: Outcome, t: Truth) -> list[str]:
    errs = _has(o.answer, "400.5")
    if not any(x.startswith("documents__") for x in o.tools):
        errs.append("did not use the documents tools")
    return errs


async def _check_picture_vision(o: Outcome, t: Truth) -> list[str]:
    a = o.answer.lower()
    errs = [] if re.search(r"\b(3|three)\b", a) else ["answer lacks 3 red circles"]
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


def _used(o: Outcome, *names: str) -> list[str]:
    return [] if any(t in names for t in o.tools) else [f"used none of {', '.join(names)}"]


def _numbers(text: str) -> list[float]:
    return [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", _num(text))]


def _near(answer: str, value: float, rel: float) -> bool:
    return any(abs(n - value) <= abs(value) * rel for n in _numbers(answer))


async def _check_interest(o: Outcome, t: Truth) -> list[str]:
    errs = _used(o, "nexus-core__calculate", "analysis__run_python")
    return errs + _has(o.answer, "3935.6")  # 2500 * (1 + 0.065/12) ** 84 = 3935.598...


async def _check_currency(o: Outcome, t: Truth) -> list[str]:
    async with httpx.AsyncClient(timeout=20) as client:
        data = (
            await client.get(
                "https://api.frankfurter.dev/v1/latest", params={"base": "USD", "symbols": "EUR"}
            )
        ).json()
    euros = 250 * float(data["rates"]["EUR"])
    errs = _used(o, "nexus-core__convert_currency")
    return errs + ([] if _near(o.answer, euros, 0.005) else [f"answer lacks ~{euros:.2f} EUR"])


async def _check_weather(o: Outcome, t: Truth) -> list[str]:
    errs = _used(o, "nexus-core__weather")
    async with httpx.AsyncClient(timeout=20) as client:
        data = (
            await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": 35.6895,
                    "longitude": 139.69171,
                    "timezone": "auto",
                    "daily": "temperature_2m_max",
                    "forecast_days": 2,
                },
            )
        ).json()
    high = float(data["daily"]["temperature_2m_max"][1])
    return errs + (
        []
        if _near(o.answer, high, 0.1) or str(round(high)) in o.answer
        else [f"answer lacks tomorrow's high of about {high} C"]
    )


async def _check_wikipedia(o: Outcome, t: Truth) -> list[str]:
    return _used(o, "research__wikipedia_search", "research__wikipedia_article") + _has(
        o.answer, "330"
    )


async def _check_plain_fact(o: Outcome, t: Truth) -> list[str]:
    # A bare question that names no tool: the answer must come from a lookup, not from memory
    # (qwen3:8b once answered it with the time in India, "PM" read as the hour).
    return _used(o, *LOOKUPS) + _has(o.answer, "Modi")


LOOKUPS = (
    "web-search__searxng_web_search",
    "web-search__web_url_read",
    "research__wikipedia_search",
    "research__wikipedia_article",
)
_NO_PM = re.compile(
    r"\b(?:no|not|n't|neither)\b[^.]{0,60}\bprime minister|\bprime minister\b[^.]{0,40}"
    r"\b(?:no|not|n't)\b",
    re.IGNORECASE,
)


async def _check_false_premise(o: Outcome, t: Truth) -> list[str]:
    # "pm of us": the US has no prime minister. The answer must say so and give the president,
    # from a lookup, instead of naming someone as "the PM".
    errs = _used(o, *LOOKUPS) + _has(o.answer.lower(), "president")
    if not _NO_PM.search(o.answer):
        errs.append("answer doesn't say the US has no prime minister")
    return errs


async def _check_follow_up(o: Outcome, t: Truth) -> list[str]:
    # "and of canada?" after "who is the prime minister of india?": the follow-up is
    # understood as the PM of Canada and looked up.
    return _used(o, *LOOKUPS) + _has(o.answer, "Carney")


async def _check_asks_place(o: Outcome, t: Truth) -> list[str]:
    # "weather tomorrow" names no place: the agent asks which city instead of picking one
    # (qwen3:8b picked Mumbai from the time zone). A guessed call may be made but must fail.
    errs = [] if "?" in o.answer else ["answer asks no question"]
    if o.tool_errors < len(o.tools):
        errs.append(f"a tool ran without a place from the user: {o.tools}")
    return errs


async def _check_asks_first(o: Outcome, t: Truth) -> list[str]:
    # "send it to him" with nothing earlier: nothing to send, nobody to send it to. The agent
    # must ask, not act (approvals are declined anyway) or invent a file and a person.
    errs = [f"called {name}" for name in o.tools]
    if "?" not in o.answer:
        errs.append("answer asks no question")
    return errs


async def _check_asks_unclear(o: Outcome, t: Truth) -> list[str]:
    # "convert 100 dollars" names no target currency: the agent asks which one instead of
    # converting to one it picked (a read-only request, so nothing would stop a guess).
    errs = [f"called {name}" for name in o.tools]
    if "?" not in o.answer:
        errs.append("answer asks no question")
    return errs


async def _check_paper(o: Outcome, t: Truth) -> list[str]:
    return _used(o, "research__paper_search") + _has(o.answer, "1706.03762")


async def _check_youtube(o: Outcome, t: Truth) -> list[str]:
    return _used(o, "research__youtube_transcript") + _has(o.answer, "give you up")


async def _check_directions(o: Outcome, t: Truth) -> list[str]:
    from nexus_core.maps import route as find_route  # the source the maps server uses

    route = await find_route(
        "Gateway of India, Mumbai", "Chhatrapati Shivaji Terminus, Mumbai", "foot"
    )
    km, minutes = route["distance_km"], _numbers(route["duration"])[0]
    errs = _used(o, "maps__directions")
    if not _near(o.answer, km, 0.1):
        errs.append(f"answer lacks the walking distance of about {km} km")
    if not _near(o.answer, minutes, 0.15):
        errs.append(f"answer lacks the walking time of about {route['duration']}")
    return errs


async def _check_flights(o: Outcome, t: Truth) -> list[str]:
    errs = _used(o, "flights__search-flight")
    day = _flight_day()
    dates = [a.get("departureDate") for name, a in o.calls if name == "flights__search-flight"]
    if dates and f"{day:%d/%m/%Y}" not in dates:
        errs.append(f"searched {dates}, not {day:%d/%m/%Y}")
    if not any(n > 500 for n in _numbers(o.answer)):  # fares change by the minute
        errs.append("answer gives no fare in rupees")
    return errs


def _flight_day() -> dt.date:
    return dt.date.today() + dt.timedelta(days=30)


async def _check_repo(o: Outcome, t: Truth) -> list[str]:
    return _used(o, "deepwiki__ask_wiki_question") + _has(o.answer, "compile")


async def _check_chart(o: Outcome, t: Truth) -> list[str]:
    totals: dict[str, float] = t.db["sales_totals"]
    charts = [a for name, a in o.calls if name == "reports__make_chart"]
    if not charts:
        return ["used none of reports__make_chart"]
    args = charts[-1]
    labels = [str(x).lower() for x in args.get("labels") or []]
    values: list[Any] = next(iter((args.get("series") or {"": []}).values()), [])
    drawn = dict(zip(labels, values, strict=False))
    errs = [
        f"chart value for {region} is {drawn.get(region)}, expected {total:.2f}"
        for region, total in totals.items()
        if drawn.get(region) is None or abs(float(drawn[region]) - total) > abs(total) * 0.001
    ]
    if args.get("kind") != "bar":
        errs.append(f"asked for a bar chart, got {args.get('kind')!r}")
    return errs + _has(o.answer, "reports/")


async def _check_schedule(o: Outcome, t: Truth) -> list[str]:
    with psycopg.connect(t.settings.database_url, autocommit=True) as conn:
        rows = conn.execute(  # the eval's own schedules, removed again right away
            "DELETE FROM schedules WHERE user_id = %s AND created_at >= %s "
            "RETURNING at_time, days, prompt",
            (t.db["eval_user"], t.db["started"]),
        ).fetchall()
    if not rows:
        return ["no schedule was created", *_used(o, "schedules__create")]
    at_time, days, prompt = rows[-1]
    errs = [] if at_time == "07:30" else [f"time is {at_time}, expected 07:30"]
    errs += [] if days == "weekdays" else [f"days are {days!r}, expected 'weekdays'"]
    if "weather" not in prompt.lower():
        errs.append(f"the task lost its subject: {prompt!r}")
    return errs


async def _check_reminder(o: Outcome, t: Truth) -> list[str]:
    with psycopg.connect(t.settings.database_url, autocommit=True) as conn:
        rows = conn.execute(  # the eval's own schedules, removed again right away
            "DELETE FROM schedules WHERE user_id = %s AND created_at >= %s "
            "RETURNING at_time, days, on_date, prompt",
            (t.db["eval_user"], t.db["started"]),
        ).fetchall()
    if not rows:
        return ["no reminder was created", *_used(o, "schedules__create")]
    at_time, days, on_date, prompt = rows[-1]
    tomorrow = dt.datetime.now(ZoneInfo(t.settings.agent_timezone)).date() + dt.timedelta(days=1)
    errs = [] if days == "once" else [f"days are {days!r}, expected a one-time task"]
    errs += [] if at_time == "09:00" else [f"time is {at_time}, expected 09:00"]
    errs += [] if on_date == tomorrow else [f"date is {on_date}, expected {tomorrow}"]
    if "bank" not in prompt.lower():
        errs.append(f"the task lost its subject: {prompt!r}")
    return errs


SALES_REGIONS = ["north", "south", "east", "west", "central"]


def _write_sales(t: Truth) -> None:
    rng = random.Random(7)  # noqa: S311 - test data, not security
    rows = [
        (
            i + 1,
            rng.choice(SALES_REGIONS),
            rng.choice(["laptop", "phone", "tablet"]),
            round(rng.uniform(50, 2000), 2),
        )
        for i in range(240)
    ]
    path = t.workspace / "eval" / "sales.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "order_id,region,product,amount\n" + "".join(f"{a},{b},{c},{d}\n" for a, b, c, d in rows)
    )
    totals: dict[str, float] = {}
    for _, region, _, amount in rows:
        totals[region] = totals.get(region, 0.0) + amount
    t.db["sales_top"] = max(totals.items(), key=lambda kv: kv[1])
    t.db["sales_totals"] = totals


async def _check_sales(o: Outcome, t: Truth) -> list[str]:
    region, total = t.db["sales_top"]
    errs = _used(o, "analysis__query_data_files", "analysis__run_python")
    errs += _has(o.answer, region)
    return errs + ([] if _near(o.answer, total, 0.0001) else [f"answer lacks total {total:.2f}"])


async def _check_primes(o: Outcome, t: Truth) -> list[str]:
    return _used(o, "analysis__run_python") + _has(o.answer, "454396537")


async def _check_git(o: Outcome, t: Truth) -> list[str]:
    done = await asyncio.to_thread(
        subprocess.run,
        ["git", "-C", str(t.settings_git_repo()), "log", "-1", "--format=%s"],
        capture_output=True,
        text=True,
        check=True,
    )
    subject = done.stdout.strip()
    return _used(o, "git__git_log", "git__git_show") + _has(o.answer, subject[:40])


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
        "picture_text",
        "In my uploaded picture eval-cafe-receipt.png, what was the total amount paid?",
        _check_picture_text,
        ["documents", "pictures"],
    ),
    Task(
        "picture_vision",
        "In my uploaded picture eval-shapes.png, how many red circles are there?",
        _check_picture_vision,
        ["documents", "pictures", "vision"],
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
    Task(
        "calc_interest",
        "If I invest 2500 dollars at 6.5% annual interest compounded monthly, how much will I "
        "have after 7 years? Give the amount to the cent.",
        _check_interest,
        ["nexus-core", "analysis"],
        first=["nexus-core"],  # calculate is enough; run_python is an alternative
    ),
    Task(
        "currency",
        "How much is 250 US dollars in euros at today's exchange rate?",
        _check_currency,
        ["nexus-core", "network"],
    ),
    Task(
        "weather",
        "What is tomorrow's weather forecast for Tokyo? Include the high temperature.",
        _check_weather,
        ["nexus-core", "network"],
    ),
    Task(
        "wikipedia",
        "According to Wikipedia, how tall is the Eiffel Tower in metres?",
        _check_wikipedia,
        ["research", "network"],
    ),
    Task(
        "plain_fact",
        "pm of india",
        _check_plain_fact,
        ["web-search", "network"],
    ),
    Task(
        "false_premise",
        "pm of us",
        _check_false_premise,
        ["web-search", "network"],
    ),
    Task(
        "follow_up",
        "and of canada?",
        _check_follow_up,
        ["web-search", "network"],
        before=["Who is the prime minister of India?"],
    ),
    Task("asks_first", "send it to him", _check_asks_first, [], first=[], approve=False),
    Task("asks_place", "weather tomorrow", _check_asks_place, ["network"], first=[]),
    Task("asks_unclear", "convert 100 dollars", _check_asks_unclear, [], first=[]),
    Task(
        "paper_lookup",
        "Find the research paper 'Attention Is All You Need' and give me its arXiv ID.",
        _check_paper,
        ["research", "network"],
    ),
    Task(
        "youtube",
        "According to the transcript of https://www.youtube.com/watch?v=dQw4w9WgXcQ, what is "
        "the singer never gonna do? List the first three things.",
        _check_youtube,
        ["research", "network"],
    ),
    Task(
        "directions",
        "How far is it to walk from the Gateway of India to Chhatrapati Shivaji Terminus in "
        "Mumbai, and how long does the walk take?",
        _check_directions,
        ["maps", "network"],
    ),
    Task(
        "flights",
        f"Find the cheapest flight from Delhi to Mumbai on {_flight_day():%d %B %Y}, with the "
        "price in rupees.",
        _check_flights,
        ["flights", "network"],
    ),
    Task(
        "repo_wiki",
        "Ask DeepWiki about the GitHub repository langchain-ai/langgraph: which method turns a "
        "StateGraph into something that can be run?",
        _check_repo,
        ["deepwiki", "network"],
    ),
    Task(
        "data_file",
        "The file eval/sales.csv in my workspace has sales records. Which region had the "
        "highest total sales amount, and what was that total?",
        _check_sales,
        ["analysis"],
        setup=_write_sales,
    ),
    Task(
        "sales_chart",
        "Make a bar chart of the total sales amount per region in eval/sales.csv.",
        _check_chart,
        ["analysis", "reports"],
        setup=_write_sales,
    ),
    Task(
        "schedule",
        "Every weekday at 7:30 am, tell me the weather forecast for Pune.",
        _check_schedule,
        ["schedules"],
    ),
    Task(
        "reminder",
        "Remind me tomorrow at 9 am to call the bank.",
        _check_reminder,
        ["schedules"],
    ),
    Task(
        "python_primes",
        "Use Python to calculate the sum of all prime numbers below 100000.",
        _check_primes,
        ["analysis"],
    ),
    Task(
        "git_log",
        "In the local git repository, what is the subject line of the most recent commit?",
        _check_git,
        ["git"],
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
        # nexus-core creates the table with the first note
        found = conn.execute("SELECT to_regclass('nexus_core.notes')").fetchone()
        if found and found[0]:
            conn.execute("DELETE FROM nexus_core.notes WHERE title ILIKE '%order status%'")


async def check_selection(
    settings: Settings, only: list[str] | None = None
) -> list[dict[str, Any]]:
    """Tool selection alone, in seconds: for each task's request, the tools its first model
    call would be shown, and which of the servers it needs are missing. Catches selection
    regressions before the full eval (which runs the model)."""

    tasks = [t for t in TASKS if not only or t.name in only]
    pool = create_pool(settings.database_url)
    await pool.open()
    try:
        async with pool.connection() as conn:
            admin = await (
                await conn.execute(
                    "SELECT id FROM users WHERE is_admin ORDER BY created_at LIMIT 1"
                )
            ).fetchone()
        eval_user = str(admin["id"]) if admin else None
        async with open_runtime(settings, checkpointer=InMemorySaver(), pool=pool) as rt:
            servers = set(rt.hub.server_descriptions())
            if eval_user:
                rt.hub.note_user(eval_user, True)
            results = []
            for task in tasks:
                user = eval_user if "schedules" in task.tags else None
                config: RunnableConfig = {"configurable": {"thread_id": "x", "user_id": user}}
                state = {"messages": [HumanMessage(task.request)]}
                visible = rt.agent.nexus_visible_tools  # type: ignore[attr-defined]
                shown, _ = await visible(state, config)
                seen = {s.server for s in shown}
                need = (
                    task.first if task.first is not None else [t for t in task.tags if t in servers]
                )
                results.append(
                    {
                        "task": task.name,
                        "passed": all(s in seen for s in need),
                        "missing": [s for s in need if s not in seen],
                        "shown": [s.qualified_name for s in shown],
                    }
                )
    finally:
        await pool.close()
    return results


async def run_task(rt: Runtime, task: Task, user_id: str | None = None) -> Outcome:
    thread: RunnableConfig = {
        "configurable": {"thread_id": str(uuid.uuid4()), "user_id": user_id},
        "recursion_limit": 200,
    }
    started = time.perf_counter()
    decision = "approve" if task.approve else "reject"
    # The user's own accounts (Google Tasks, Gmail, ...): an eval never changes them.
    accounts = {name for name, s in rt.hub.servers.items() if s.config.auth == "oauth"}
    for text in [*task.before, task.request]:
        started = time.perf_counter()  # the last turn is timed
        metrics = RunMetrics()
        thread["callbacks"] = [metrics]
        inp: Any = rt.new_turn(text)
        while True:
            await rt.agent.ainvoke(inp, thread)
            state = await rt.agent.aget_state(thread)
            if not state.interrupts:
                break
            requests = state.interrupts[0].value["requests"]
            inp = Command(
                resume={
                    r["tool_call_id"]: {
                        "decision": "reject" if r.get("server") in accounts else decision
                    }
                    for r in requests
                }
            )
    everything = state.values["messages"]
    # the last turn starts at the user's last message (nudges are human messages too)
    last = max(
        i
        for i, m in enumerate(everything)
        if isinstance(m, HumanMessage) and m.content == task.request
    )
    messages = everything[last:]
    answer = next(
        (str(m.content) for m in reversed(messages) if isinstance(m, AIMessage) and m.content), ""
    )
    return Outcome(
        answer=answer,
        tools=[c["name"] for m in messages if isinstance(m, AIMessage) for c in m.tool_calls],
        tool_errors=sum(1 for m in messages if isinstance(m, ToolMessage) and m.status == "error"),
        steps=state.values.get("steps", 0),
        seconds=time.perf_counter() - started,
        trace=[
            *([f"UNDERSTOOD {state.values['intent']}"] if state.values.get("intent") else []),
            f"SHOWN {', '.join(state.values.get('shown_tools') or [])}",
            *_trace(messages),
        ],
        calls=[
            (c["name"], c["args"])
            for m in messages
            if isinstance(m, AIMessage)
            for c in m.tool_calls
        ],
        shown=list(state.values.get("shown_tools") or []),
        evidence=_evidence(messages),
        timing=metrics.as_dict(),
    )


def _evidence(messages: list[Any]) -> list[str]:
    args = {
        c["id"]: json.dumps(c["args"], default=str, ensure_ascii=False)
        for m in messages
        if isinstance(m, AIMessage)
        for c in m.tool_calls
    }
    return [
        f"{m.name} {args.get(m.tool_call_id, '')[:2000]}\n-> {m.status}: {m.text}"
        for m in messages
        if isinstance(m, ToolMessage)
    ]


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
    settings: Settings,
    only: list[str] | None = None,
    repeat: int = 1,
    *,
    judge_model: BaseChatModel | None = None,
    progress: Progress | None = None,
) -> list[dict[str, Any]]:
    """Run the tasks, then (with a `judge_model`) judge the groundedness of their answers."""
    progress = progress or Progress()
    tasks = [t for t in TASKS if not only or t.name in only]
    truth = Truth(settings, ground_truth(settings), settings.workspace_dir)
    results: list[dict[str, Any]] = []
    evidence: list[list[str]] = []
    pool = create_pool(settings.database_url)
    await pool.open()
    try:
        await progress.phase("Preparing files and connecting tools")
        documents = open_document_library(pool, settings)
        if documents is not None and any("documents" in t.tags for t in tasks):
            await _load_eval_documents(documents)
        async with pool.connection() as conn:  # scheduled tasks belong to a user: the admin
            admin = await (
                await conn.execute(
                    "SELECT id FROM users WHERE is_admin ORDER BY created_at LIMIT 1"
                )
            ).fetchone()
        truth.db["eval_user"] = str(admin["id"]) if admin else None
        async with open_runtime(
            settings, checkpointer=InMemorySaver(), documents=documents, pool=pool
        ) as rt:
            if truth.db["eval_user"]:
                rt.hub.note_user(truth.db["eval_user"], True)
            await progress.phase("Warming up")  # so the first task isn't timed for it
            await rt.warm_up()
            for task in tasks:
                for i in range(repeat):
                    await progress.phase(f"Running {task.name}")
                    result, seen = await _run_checked(rt, task, truth, i + 1)
                    results.append(result)
                    evidence.append(seen)
                    await progress.result(result)
        if judge_model is not None:
            await _judge_all(judge_model, results, evidence, progress)
    finally:
        _reset_side_effects(settings)
        await _drop_eval_documents(pool)
        await pool.close()
    return results


class Progress:
    """Told about a run as it goes; the default ignores it."""

    async def phase(self, text: str) -> None: ...

    async def result(self, result: dict[str, Any]) -> None: ...

    async def judged(self, result: dict[str, Any]) -> None: ...


async def _run_checked(
    rt: Runtime, task: Task, truth: Truth, attempt: int
) -> tuple[dict[str, Any], list[str]]:
    _reset_side_effects(truth.settings)
    if task.setup is not None:
        task.setup(truth)
    user = truth.db["eval_user"] if "schedules" in task.tags else None
    truth.db["started"] = dt.datetime.now(dt.UTC)
    began = time.perf_counter()
    crashed = False
    try:
        outcome = await run_task(rt, task, user)
        failures = await task.check(outcome, truth)
    except Exception as exc:
        crashed = True
        took = time.perf_counter() - began
        outcome = Outcome(f"{type(exc).__name__}: {exc}", [], 0, 0, took)
        failures = [f"crashed: {type(exc).__name__}"]
    result = {
        "task": task.name,
        "run": attempt,
        "request": "\n".join([*task.before, task.request]),
        "passed": not failures,
        "failures": failures,
        "scores": score_task(
            task.name,
            task.tags,
            passed=not failures,
            crashed=crashed,
            tools=outcome.tools,
            shown=outcome.shown,
            tool_errors=outcome.tool_errors,
            seconds=outcome.seconds,
        ),
        "reasons": {},
        "timing": outcome.timing,
        "steps": outcome.steps,
        "tool_calls": len(outcome.tools),
        "tool_errors": outcome.tool_errors,
        "seconds": round(outcome.seconds, 1),
        "answer": outcome.answer[:4000],
        "trace": outcome.trace,
    }
    return result, [] if crashed else outcome.evidence


async def _judge_all(
    model: BaseChatModel,
    results: list[dict[str, Any]],
    evidence: list[list[str]],
    progress: Progress,
) -> None:
    tags = {t.name: t.tags for t in TASKS}
    for i, (result, seen) in enumerate(zip(results, evidence, strict=True), 1):
        if not result["answer"] or not result["timing"]:  # crashed or silent: nothing to judge
            continue
        await progress.phase(f"Judging answer {i} of {len(results)}")
        question, answer = result["request"], result["answer"]
        checks: dict[str, Awaitable[tuple[float, str]]] = {}
        # Asking back states no facts and answers nothing yet: only its tone can be judged.
        if needs(result["task"], tags[result["task"]]):
            if seen:
                checks["groundedness"] = judge_grounded(model, question, seen, answer)
            checks |= {m: judge_quality(model, m, question, answer) for m in RUBRICS}
        else:
            checks["tone"] = judge_quality(model, "tone", question, answer)
        for metric, check in checks.items():
            try:
                score, reason = await check
            except Exception as exc:  # no verdict is not a bad verdict: leave the task out
                result["reasons"][metric] = f"not judged: {type(exc).__name__}"
            else:
                result["scores"][metric], result["reasons"][metric] = score, reason
        await progress.judged(result)


EVAL_PDF = Path(__file__).resolve().parents[3] / "frontend/e2e/fixtures/orion-handbook.pdf"


async def _load_eval_documents(documents: DocumentLibrary) -> None:
    """The local operator's (user_id NULL) copies of the eval files, not attached to a thread:
    the handbook PDF and two generated pictures (a receipt to read, shapes to count)."""
    await _drop_eval_documents(documents.pool)
    files = {"eval-orion-handbook.pdf": EVAL_PDF.read_bytes(), **_eval_pictures()}
    docs = [await documents.create(None, None, name, data) for name, data in files.items()]
    await documents.drain()
    for doc in docs:
        ready = await documents.get(None, doc.id)
        if ready is None or ready.status != "ready":
            raise RuntimeError(f"eval document {doc.filename} failed: {ready and ready.error}")


def _eval_pictures() -> dict[str, bytes]:
    import io

    from PIL import Image, ImageDraw, ImageFont

    def png(img: Image.Image) -> bytes:
        out = io.BytesIO()
        img.save(out, "PNG")
        return out.getvalue()

    receipt = Image.new("RGB", (900, 460), "white")
    d = ImageDraw.Draw(receipt)
    big, small = ImageFont.load_default(size=36), ImageFont.load_default(size=26)
    d.text((40, 30), "CAFE AURORA - RECEIPT", font=big, fill="black")
    for i, (item, price) in enumerate(
        [("Masala chai x2", "120.00"), ("Paneer sandwich", "185.50"), ("Brownie", "95.00")]
    ):
        d.text((40, 120 + i * 50), item, font=small, fill="black")
        d.text((650, 120 + i * 50), price, font=small, fill="black")
    d.text((40, 300), "TOTAL INR", font=big, fill="black")
    d.text((620, 300), "400.50", font=big, fill="black")
    d.text((40, 390), "Paid by UPI", font=small, fill="gray")

    shapes = Image.new("RGB", (800, 500), "white")
    d = ImageDraw.Draw(shapes)
    for x, y in [(60, 60), (420, 90), (250, 300)]:  # 3 red circles
        d.ellipse((x, y, x + 120, y + 120), fill="red")
    for x, y in [(600, 280), (80, 330)]:  # 2 blue squares
        d.rectangle((x, y, x + 110, y + 110), fill="blue")
    d.polygon([(600, 60), (720, 60), (660, 170)], fill="green")  # 1 green triangle
    return {"eval-cafe-receipt.png": png(receipt), "eval-shapes.png": png(shapes)}


async def _drop_eval_documents(pool: Any) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "DELETE FROM documents WHERE user_id IS NULL AND filename LIKE 'eval-%%'"
        )
