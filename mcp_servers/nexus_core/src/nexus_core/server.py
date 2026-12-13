"""nexus-core: the custom MCP server shipped with Nexus.

Tools are annotated (readOnlyHint / destructiveHint / idempotentHint / openWorldHint) so the
agent's policy engine can decide what needs human approval without hardcoding tool names.
"""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from nexus_core import __version__, calc, timeutils, weather
from nexus_core.common import DESTRUCTIVE, READ, READ_WEB, WRITE, SourceError, run
from nexus_core.fetch import FetchError, fetch_markdown
from nexus_core.store import Store

DEFAULT_TZ = os.environ.get("NEXUS_CORE_TIMEZONE", "UTC")

mcp = MCPServer(
    name="nexus-core",
    version=__version__,
    instructions=(
        "Personal notes & tasks, timezone math, meeting-slot finding, web page reading, exact "
        "arithmetic, unit and currency conversion, and weather. "
        "Use find_common_slots after collecting busy times from calendars. "
        "Use fetch_url to read a page found via web search. "
        "Never do arithmetic in your head: use calculate, convert_units or convert_currency."
    ),
)
store = Store()


def _tz_or_error(name: str | None) -> str:
    name = name or DEFAULT_TZ
    try:
        timeutils.tz(name)
    except timeutils.TimeError as exc:
        raise ToolError(str(exc)) from exc
    return name


# --------------------------------------------------------------------------- time
@mcp.tool(annotations=READ)
def time_now(
    timezone: Annotated[str | None, Field(description="IANA timezone, e.g. 'Asia/Kolkata'")] = None,
    compare_to: Annotated[
        str | None,
        Field(
            description="Optional second IANA timezone: also returns its current time and "
            "how many hours apart the two zones are"
        ),
    ] = None,
) -> dict[str, str]:
    """Current date, time and weekday in a timezone. For two places, pass compare_to instead of
    calculating offsets yourself. Today's date is already in your instructions, so relative dates
    like 'tomorrow' need no call."""
    try:
        return timeutils.now_in(_tz_or_error(timezone), compare_to)
    except timeutils.TimeError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ)
def time_convert(
    datetime_iso: Annotated[str, Field(description="ISO-8601 datetime, e.g. 2026-12-08T15:00")],
    from_timezone: str,
    to_timezone: str,
) -> dict[str, str]:
    """Convert a datetime from one IANA timezone to another. Also returns how many hours
    apart the two zones are (`difference`): use it for "how far apart" questions."""
    try:
        return timeutils.convert(datetime_iso, from_timezone, to_timezone)
    except timeutils.TimeError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ)
def find_common_slots(
    busy: Annotated[
        list[dict[str, str]],
        Field(description="Busy intervals of all attendees: [{'start': ISO, 'end': ISO}, ...]"),
    ],
    window_start: Annotated[str, Field(description="ISO datetime: search from")],
    window_end: Annotated[str, Field(description="ISO datetime: search until")],
    duration_minutes: Annotated[int, Field(gt=0, le=24 * 60)],
    timezone: str | None = None,
    workday_start: str = "09:00",
    workday_end: str = "18:00",
    include_weekends: bool = False,
    max_results: Annotated[int, Field(gt=0, le=50)] = 10,
) -> list[dict[str, str]]:
    """Find free meeting slots of a given length that avoid every busy interval, within
    working hours. Pass ALL busy intervals. Each result has suggested_start/suggested_end
    (exactly duration_minutes long, use these when proposing a meeting) and the full free
    window free_from/free_until."""
    try:
        return timeutils.find_common_slots(
            busy,
            window_start,
            window_end,
            duration_minutes,
            _tz_or_error(timezone),
            workday_start,
            workday_end,
            include_weekends,
            max_results,
        )
    except timeutils.TimeError as exc:
        raise ToolError(str(exc)) from exc


# --------------------------------------------------------------------------- web
@mcp.tool(annotations=READ_WEB)
async def fetch_url(
    url: Annotated[str, Field(description="Public http(s) URL")],
    max_chars: Annotated[int, Field(gt=500, le=100_000)] = 20_000,
    start: Annotated[int, Field(ge=0, description="Offset for paging long pages")] = 0,
) -> dict[str, object]:
    """Read a public web page as clean markdown (online PDFs too, as text). Long pages are
    paged: call again with start=next_start to continue. Internal/private network addresses
    are refused."""
    try:
        return await fetch_markdown(url, max_chars=max_chars, start=start)
    except FetchError as exc:
        raise ToolError(str(exc)) from exc


# --------------------------------------------------------------------------- numbers
@mcp.tool(annotations=READ)
def calculate(
    expression: Annotated[
        str,
        Field(
            description="One arithmetic expression, e.g. '2500 * (1 + 0.065/12) ** (12*7)' or "
            "'sqrt(2) * 15 / 100'. No thousands separators."
        ),
    ],
) -> dict[str, Any]:
    """Evaluate an arithmetic expression exactly: + - * / // % ** (or ^), parentheses, and
    math functions (sqrt, log, exp, sin, round, min, max, factorial, ...) and constants (pi,
    e). Use it for every calculation, including percentages and interest. For several steps
    or loops, use run_python instead."""
    try:
        return calc.calculate(expression)
    except calc.CalcError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ)
def convert_units(
    value: float,
    from_unit: Annotated[str, Field(description="e.g. 'mile', 'kg', 'degF', 'km/h', 'cup'")],
    to_unit: Annotated[str, Field(description="e.g. 'km', 'pound', 'degC', 'mph', 'ml'")],
) -> dict[str, Any]:
    """Convert a quantity between units of length, mass, volume, temperature, speed, area,
    time, energy, pressure, data size and more."""
    try:
        return calc.convert_units(value, from_unit, to_unit)
    except calc.CalcError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_WEB)
async def convert_currency(
    amount: float,
    from_currency: Annotated[str, Field(description="3-letter code, e.g. USD")],
    to_currency: Annotated[str, Field(description="3-letter code, e.g. INR")],
    date: Annotated[
        str | None, Field(description="YYYY-MM-DD for a past rate; omit for the latest")
    ] = None,
) -> dict[str, Any]:
    """Convert money between currencies at the European Central Bank's daily reference rate
    (about 30 major currencies). Returns the rate, the converted amount and the rate's date."""
    try:
        return await calc.convert_currency(amount, from_currency, to_currency, date)
    except (calc.CalcError, SourceError) as exc:
        raise ToolError(str(exc)) from exc


# --------------------------------------------------------------------------- weather
@mcp.tool(name="weather", annotations=READ_WEB)
async def weather_tool(
    location: Annotated[
        str,
        Field(
            description="The city the user named, optionally with its country after a comma. "
            "If they named none, ask them which city; don't pick one yourself."
        ),
    ],
    days: Annotated[
        int, Field(ge=1, le=16, description="Days of forecast from today (at least 3 are given)")
    ] = 3,
    units: Literal["metric", "imperial"] = "metric",
) -> dict[str, Any]:
    """Current weather and the daily forecast (conditions, min/max temperature, rain chance,
    wind, sunrise/sunset) for a place. Each day is labelled: "today", "tomorrow", then the
    weekday; dates are in the place's own time zone."""
    try:
        return await weather.forecast(location, days, units)
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


# --------------------------------------------------------------------------- notes
@mcp.tool(annotations=WRITE)
async def notes_save(
    title: Annotated[str, Field(min_length=1, max_length=300)],
    content: Annotated[str, Field(min_length=1)],
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Save a note to the user's personal knowledge base."""
    return await store.note_save(title, content, [t.lower() for t in tags or []])


@mcp.tool(annotations=READ)
async def notes_search(
    query: Annotated[str, Field(min_length=1)],
    tag: str | None = None,
    limit: Annotated[int, Field(gt=0, le=50)] = 10,
) -> list[dict[str, Any]]:
    """Search the user's saved notes (what they saved or wrote down) by keywords; supports
    quotes and -exclusion."""
    return await store.note_search(query, tag.lower() if tag else None, limit)


@mcp.tool(annotations=READ)
async def notes_get(note_id: int) -> dict[str, Any]:
    """Get one note by id."""
    note = await store.note_get(note_id)
    if note is None:
        raise ToolError(f"note {note_id} not found")
    return note


@mcp.tool(annotations=DESTRUCTIVE)
async def notes_delete(note_id: int) -> dict[str, Any]:
    """Permanently delete a note."""
    if not await store.note_delete(note_id):
        raise ToolError(f"note {note_id} not found")
    return {"deleted": note_id}


# --------------------------------------------------------------------------- tasks
@mcp.tool(annotations=WRITE)
async def tasks_create(
    title: Annotated[str, Field(min_length=1, max_length=300)],
    details: str = "",
    due_at: Annotated[str | None, Field(description="ISO datetime with offset")] = None,
) -> dict[str, Any]:
    """Create a to-do item or reminder for the user (optionally with a due date/time)."""
    return await store.task_create(title, details, due_at)


@mcp.tool(annotations=READ)
async def tasks_list(
    status: Literal["open", "done", "all"] = "open",
    limit: Annotated[int, Field(gt=0, le=100)] = 25,
) -> list[dict[str, Any]]:
    """List the user's to-do items and reminders."""
    return await store.task_list(status, limit)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)
)
async def tasks_complete(task_id: int) -> dict[str, Any]:
    """Mark a to-do item as done."""
    task = await store.task_complete(task_id)
    if task is None:
        raise ToolError(f"task {task_id} not found")
    return task


# --------------------------------------------------------------------------- resources
@mcp.resource("nexus://about", mime_type="application/json")
def about() -> dict[str, Any]:
    """What this server offers."""
    return {"name": "nexus-core", "version": __version__, "default_timezone": DEFAULT_TZ}


@mcp.resource("notes://recent", mime_type="application/json")
async def recent_notes() -> list[dict[str, Any]]:
    """The 10 most recently updated notes."""
    return await store.note_recent(10)


@mcp.resource("notes://{note_id}", mime_type="application/json")
async def note_resource(note_id: str) -> dict[str, Any]:
    """A single note by id."""
    note = await store.note_get(int(note_id))
    if note is None:
        raise ToolError(f"note {note_id} not found")
    return note


# --------------------------------------------------------------------------- prompts
@mcp.prompt()
def research_report(topic: str) -> str:
    """Research a topic on the web and write a sourced report."""
    return (
        f"Research '{topic}'. Search the web, read the 3-5 most relevant sources with fetch_url, "
        "then write a structured report: summary, key findings (each with its source URL), "
        "open questions. Offer to save it with notes_save."
    )


@mcp.prompt()
def meeting_scheduler(attendees: str, duration_minutes: str, window: str) -> str:
    """Find a meeting time for several people and propose it."""
    return (
        f"Schedule a {duration_minutes}-minute meeting with {attendees} during {window}. "
        "1) call time_now; 2) collect busy times from the calendar tools; "
        "3) call find_common_slots; 4) propose the 3 best slots and wait for confirmation "
        "before creating any event."
    )


@mcp.prompt()
def daily_briefing() -> str:
    """Summarize today's agenda, open tasks and important unread email."""
    return (
        "Prepare my daily briefing: call time_now, list today's calendar events, list open "
        "tasks with tasks_list, and summarize important unread emails. Be concise."
    )


def main() -> None:
    run(mcp, port=8765)


if __name__ == "__main__":
    main()
