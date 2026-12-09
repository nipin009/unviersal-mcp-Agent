"""Scheduled tasks: timing rules (unit) and storage, claiming and running (Postgres)."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from nexus.config import Settings
from nexus.schedules.timing import (
    ONCE,
    ScheduleError,
    describe,
    next_run,
    parse_date,
    parse_days,
    parse_time,
    relative_time,
)
from nexus.schedules.tools import wants_schedule

UTC = dt.UTC


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("8", "08:00"),
        ("8:30", "08:30"),
        ("18:05", "18:05"),
        ("6 pm", "18:00"),
        ("12am", "00:00"),
        ("12:15 PM", "12:15"),
    ],
)
def test_parse_time(text: str, expected: str) -> None:
    assert parse_time(text) == expected


@pytest.mark.parametrize("text", ["25:00", "8:61", "13pm", "noon", ""])
def test_parse_time_rejects(text: str) -> None:
    with pytest.raises(ScheduleError):
        parse_time(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("daily", "daily"),
        ("Weekdays", "weekdays"),
        ("weekends", "weekends"),
        ("Monday and Friday", "mon,fri"),
        ("fri, mon, mon", "mon,fri"),
        ("mon tue wed thu fri sat sun", "daily"),
    ],
)
def test_parse_days(text: str, expected: str) -> None:
    assert parse_days(text) == expected


def test_parse_days_rejects_unknown_words() -> None:
    with pytest.raises(ScheduleError, match="weekdays"):
        parse_days("every other blue moon")


def test_next_run_skips_to_allowed_days_in_local_time() -> None:
    # Friday 2026-12-04 09:00 in Kolkata (03:30 UTC): the next weekday 08:00 is Monday.
    after = dt.datetime(2026, 12, 4, 3, 30, tzinfo=UTC)
    nxt = next_run("08:00", "weekdays", "Asia/Kolkata", after)
    assert nxt == dt.datetime(2026, 12, 7, 2, 30, tzinfo=UTC)
    # Strictly after: at exactly the run time, the next run is the following day.
    assert next_run("08:00", "daily", "Asia/Kolkata", nxt) == nxt + dt.timedelta(days=1)


def test_next_run_keeps_local_time_across_dst() -> None:
    before = dt.datetime(2026, 3, 7, 12, 0, tzinfo=UTC)  # New York switches on 8 March
    first = next_run("08:00", "daily", "America/New_York", before)
    second = next_run("08:00", "daily", "America/New_York", first)
    assert first.hour == 13 and second.hour == 12  # 08:00 EST, then 08:00 EDT
    # 02:30 does not exist on the switch day: it runs at the real 03:30 instead.
    gap = next_run("02:30", "daily", "America/New_York", first)
    assert gap == dt.datetime(2026, 3, 8, 7, 30, tzinfo=UTC)


# Tuesday 8 December 2026, 10:00 in Kolkata.
NOW = dt.datetime(2026, 12, 8, 4, 30, tzinfo=UTC)
KOL = "Asia/Kolkata"


@pytest.mark.parametrize(
    ("text", "at", "expected"),
    [
        ("today", "18:00", dt.date(2026, 12, 8)),
        ("Tomorrow", "09:00", dt.date(2026, 12, 9)),
        ("day after tomorrow", "09:00", dt.date(2026, 12, 10)),
        ("friday", "09:00", dt.date(2026, 12, 11)),
        ("next Fri", "09:00", dt.date(2026, 12, 11)),
        ("tue", "18:00", dt.date(2026, 12, 8)),  # today, still ahead
        ("tuesday", "08:00", dt.date(2026, 12, 15)),  # today's has passed: next week
        ("2027-01-05", "09:00", dt.date(2027, 1, 5)),
    ],
)
def test_parse_date(text: str, at: str, expected: dt.date) -> None:
    assert parse_date(text, at, KOL, NOW) == expected


def test_parse_date_rejects() -> None:
    with pytest.raises(ScheduleError):
        parse_date("someday", "09:00", KOL, NOW)


def test_relative_time() -> None:
    assert relative_time("in 20 minutes", NOW) == NOW + dt.timedelta(minutes=20)
    assert relative_time("in an hour", NOW) == NOW + dt.timedelta(hours=1)
    assert relative_time("In 2 hrs", NOW) == NOW + dt.timedelta(hours=2)
    assert relative_time("8 pm", NOW) is None
    with pytest.raises(ScheduleError):
        relative_time("in 900 hours", NOW)


def test_one_time_schedule_runs_once() -> None:
    day = dt.date(2026, 12, 9)
    first = next_run("09:00", ONCE, KOL, NOW, day)
    assert first == dt.datetime(2026, 12, 9, 3, 30, tzinfo=UTC)
    assert next_run("09:00", ONCE, KOL, first, day) is None  # after it ran: never again
    assert describe("09:00", ONCE, day) == "once on Wed 09 Dec 2026 at 09:00"


def test_describe() -> None:
    assert describe("08:00", "weekdays") == "every weekday at 08:00"
    assert describe("18:30", "mon,thu") == "every Mon, Thu at 18:30"


# ---------------------------------------------------------------------- Postgres
async def _pool_and_user(settings: Settings) -> tuple[Any, str]:
    from nexus.db.migrations import migrate
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user

    pool = create_pool(settings.database_url)
    await pool.open()
    await migrate(pool)
    user = await create_user(pool, f"s{uuid.uuid4().hex[:8]}@test.local", "a long password!")
    return pool, str(user.id)


class _Runs:
    """Stands in for the run manager: records starts and ends each run at once."""

    def __init__(self, fail_first: bool = False) -> None:
        self.started: list[tuple[str, str, str]] = []
        self.after_turn: list[bool] = []
        self.fail_first = fail_first

    def start(
        self, thread_id: str, user_id: str, inp: Any, after_turn: bool = True
    ) -> AsyncIterator[dict[str, Any]]:
        if self.fail_first:
            self.fail_first = False
            raise RuntimeError("model unavailable")
        self.started.append((thread_id, user_id, inp["messages"][0]["content"]))
        self.after_turn.append(after_turn)

        async def events() -> AsyncIterator[dict[str, Any]]:
            yield {"type": "run_started"}
            yield {"type": "done", "status": "completed"}

        return events()


@pytest.mark.integration
async def test_due_schedules_run_once_and_move_on(test_settings: Settings) -> None:
    import asyncio

    from nexus.runtime import Runtime
    from nexus.schedules import store
    from nexus.schedules.runner import Scheduler

    pool, uid = await _pool_and_user(test_settings)
    try:
        created_at = dt.datetime(2026, 12, 7, 2, 0, tzinfo=UTC)  # 07:30 in Kolkata
        s = await store.create(
            pool,
            uid,
            "Tech news",
            "Top 5 tech stories.",
            "8:00",
            "daily",
            "Asia/Kolkata",
            now=created_at,
        )
        assert s["next_run_at"] == dt.datetime(2026, 12, 7, 2, 30, tzinfo=UTC)
        assert s["when"] == "every day at 08:00"

        runs = _Runs()
        sched = Scheduler(pool, runs, Runtime.new_turn)  # type: ignore[arg-type]
        assert await sched.tick(dt.datetime(2026, 12, 7, 2, 29, tzinfo=UTC)) == 0
        due = dt.datetime(2026, 12, 7, 2, 31, tzinfo=UTC)
        assert await sched.tick(due) == 1
        assert await sched.tick(due) == 0  # claimed: never twice
        await asyncio.gather(*sched._tasks)

        ((tid, user, request),) = runs.started
        assert user == uid and request.startswith("Top 5 tech stories.")
        assert runs.after_turn == [False]  # no prompt prewarm for a run nobody replies to
        assert 'Scheduled task "Tech news"' in request and "Monday 07 December 2026" in request
        after = await store.get(pool, uid, str(s["id"]))
        assert after is not None
        assert after["next_run_at"] == dt.datetime(2026, 12, 8, 2, 30, tzinfo=UTC)
        assert str(after["last_thread_id"]) == tid and after["last_status"] == "completed"

        paused = await store.set_enabled(pool, uid, str(s["id"]), False)
        assert paused is not None and paused["next_run_at"] is None
        assert await sched.tick(dt.datetime(2027, 1, 1, tzinfo=UTC)) == 0
    finally:
        await pool.close()


@pytest.mark.integration
async def test_a_failing_schedule_does_not_skip_the_others(test_settings: Settings) -> None:
    import asyncio

    from nexus.runtime import Runtime
    from nexus.schedules import store
    from nexus.schedules.runner import Scheduler

    pool, uid = await _pool_and_user(test_settings)
    try:
        created_at = dt.datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
        a, b = [
            await store.create(pool, uid, t, "Do it.", "8:00", "daily", "UTC", now=created_at)
            for t in ("First", "Second")
        ]
        runs = _Runs(fail_first=True)
        sched = Scheduler(pool, runs, Runtime.new_turn)  # type: ignore[arg-type]
        assert await sched.tick(dt.datetime(2026, 12, 7, 8, 1, tzinfo=UTC)) == 2
        await asyncio.gather(*sched._tasks)
        statuses = {
            s["title"]: s["last_status"]
            for s in [await store.get(pool, uid, str(x["id"])) for x in (a, b)]
            if s is not None
        }
        assert sorted(statuses.values()) == ["completed", "error"]
        assert len(runs.started) == 1
    finally:
        async with pool.connection() as conn:  # past due: keep them from other tests' schedulers
            await conn.execute("DELETE FROM schedules WHERE user_id = %s", (uid,))
        await pool.close()


@pytest.mark.integration
async def test_one_time_schedules(test_settings: Settings) -> None:
    from nexus.schedules import store

    pool, uid = await _pool_and_user(test_settings)
    try:
        s = await store.create(
            pool, uid, "Bank", "Remind me to call the bank.", "9 am", "daily", KOL, NOW, "tomorrow"
        )
        assert s["days"] == ONCE and s["on_date"] == dt.date(2026, 12, 9)
        assert s["next_run_at"] == dt.datetime(2026, 12, 9, 3, 30, tzinfo=UTC)
        assert s["when"] == "once on Wed 09 Dec 2026 at 09:00"

        soon = await store.create(pool, uid, "Stretch", "Stretch.", "in 20 minutes", "", KOL, NOW)
        assert soon["next_run_at"] == NOW + dt.timedelta(minutes=20)
        assert soon["at_time"] == "10:20" and soon["on_date"] == dt.date(2026, 12, 8)

        with pytest.raises(ScheduleError, match="already passed"):
            await store.create(pool, uid, "Late", "x", "8 am", "", KOL, NOW, "today")

        (claimed,) = await store.claim_due(pool, NOW + dt.timedelta(minutes=21))
        assert claimed["title"] == "Stretch"
        after = await store.get(pool, uid, str(soon["id"]))
        assert after is not None and not after["enabled"] and after["next_run_at"] is None
        with pytest.raises(ScheduleError, match="has passed"):
            await store.set_enabled(pool, uid, str(soon["id"]), True)
    finally:
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM schedules WHERE user_id = %s", (uid,))
        await pool.close()


@pytest.mark.integration
async def test_runs_cut_off_by_a_restart_are_marked_interrupted(test_settings: Settings) -> None:
    from nexus.schedules import store

    pool, uid = await _pool_and_user(test_settings)
    try:
        s = await store.create(pool, uid, "News", "News.", "8:00", "daily", "UTC")
        await store.record(pool, s["id"], None, "running")
        assert await store.reset_stale(pool) >= 1
        after = await store.get(pool, uid, str(s["id"]))
        assert after is not None and after["last_status"] == "interrupted"
    finally:
        await pool.close()


@pytest.mark.integration
async def test_schedule_tools_are_per_user(test_settings: Settings) -> None:
    from nexus.mcp.local import ToolContext, tool_context
    from nexus.schedules.tools import ScheduleTools

    pool, uid = await _pool_and_user(test_settings)
    _, other = await _pool_and_user(test_settings)
    tools = ScheduleTools(pool, "Europe/Berlin")
    try:
        tool_context.set(ToolContext(uid, None))
        made = await tools.call(
            "create",
            {
                "title": "Standup",
                "task": "Summarize my open tasks.",
                "time": "9:15",
                "days": "weekdays",
            },
        )
        assert not made.is_error
        assert json.loads(made.content[0].text)["created"]["when"] == (  # type: ignore[union-attr]
            "every weekday at 09:15 (Europe/Berlin)"
        )
        bad = await tools.call("create", {"title": "x", "task": "y", "time": "25:00"})
        assert bad.is_error and "out of range" in bad.content[0].text  # type: ignore[union-attr]

        tool_context.set(ToolContext(other, None))
        listed = json.loads((await tools.call("list", {})).content[0].text)  # type: ignore[union-attr]
        assert listed == {"schedules": []}
        assert (await tools.call("delete", {"schedule": "Standup"})).is_error

        tool_context.set(ToolContext(uid, None))
        gone = await tools.call("delete", {"schedule": "standup"})
        assert not gone.is_error
        listed = json.loads((await tools.call("list", {})).content[0].text)  # type: ignore[union-attr]
        assert listed == {"schedules": []}
    finally:
        tool_context.set(None)
        await pool.close()


@pytest.mark.integration
async def test_schedule_routes(test_settings: Settings) -> None:
    import asyncio

    from langchain_core.messages import AIMessage
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user
    from test_api import login
    from test_documents import app_with

    async with app_with(test_settings, [AIMessage("Here are today's stories.")]) as (client, _):
        h = await login(client)
        body = {"title": "News", "prompt": "Top stories.", "at_time": "7:45 am", "days": "mon,fri"}
        made = await client.post("/schedules", headers=h, json=body)
        assert made.status_code == 201, made.text
        s = made.json()
        assert s["when"] == "every Mon, Fri at 07:45" and s["enabled"]
        bad = await client.post("/schedules", headers=h, json={**body, "days": "someday"})
        assert bad.status_code == 422

        ran = await client.post(f"/schedules/{s['id']}/run", headers=h)
        assert ran.status_code == 202
        tid = ran.json()["thread_id"]
        for _ in range(50):  # the run finishes in the background
            (now,) = (await client.get("/schedules", headers=h)).json()
            if now["last_status"] == "completed":
                break
            await asyncio.sleep(0.1)
        assert now["last_status"] == "completed" and now["last_thread_id"] == tid
        for _ in range(50):  # the result waits, unread, at the top of the list
            listed = (await client.get("/threads", headers=h)).json()
            if listed[0]["id"] == tid and listed[0]["unread"]:
                break
            await asyncio.sleep(0.1)
        assert listed[0]["id"] == tid and listed[0]["unread"] is True
        thread = (await client.get(f"/threads/{tid}", headers=h)).json()
        assert thread["unread"] is False  # opened: read
        listed = (await client.get("/threads", headers=h)).json()
        assert not next(t for t in listed if t["id"] == tid)["unread"]
        assert thread["title"].startswith("News · ")
        assert "Here are today's stories." in str(thread["messages"][-1]["content"])

        paused = await client.patch(f"/schedules/{s['id']}", headers=h, json={"enabled": False})
        assert paused.json()["enabled"] is False and paused.json()["next_run_at"] is None

        pool = create_pool(test_settings.database_url)
        await pool.open()
        email = f"o{uuid.uuid4().hex[:8]}@test.local"
        await create_user(pool, email, "another long password")
        await pool.close()
        other = await login(client, email, "another long password")
        assert (await client.get("/schedules", headers=other)).json() == []
        assert (await client.post(f"/schedules/{s['id']}/run", headers=other)).status_code == 404
        assert (await client.delete(f"/schedules/{s['id']}", headers=other)).status_code == 404
        assert (await client.delete(f"/schedules/{s['id']}", headers=h)).status_code == 204


@pytest.mark.parametrize(
    "text",
    [
        "Every weekday at 7:30 am, tell me the weather forecast for Pune.",
        "Each Monday at 9 am summarise my open GitHub issues.",
        "every morning give me the top tech news",
        "Remind me daily at 6 pm to check the sales numbers.",
        "Send me the USD to INR rate every day at 10.",
        "On weekdays at 8, list my unread mail.",
        "Remind me tomorrow at 9 am to call the bank.",
        "Set a reminder for Friday at 5 pm: submit the timesheet.",
    ],
)
def test_wants_schedule(text: str) -> None:
    assert wants_schedule(text)


@pytest.mark.parametrize(
    "text",
    [
        "What's the weather forecast for Pune?",
        "List every file in the workspace.",
        "Show the daily revenue for March.",
        "How many customers does each region have?",
    ],
)
def test_wants_schedule_ignores_one_off_requests(text: str) -> None:
    assert not wants_schedule(text)


async def test_recurring_request_offers_the_create_tool() -> None:
    """Retrieval ranks the task's own tool (weather) first; the create tool must still be shown."""
    from fakes import FakeHub, ScriptedModel, _spec
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from mcp.types import ToolAnnotations
    from nexus.agent.graph import AgentConfig, build_agent
    from nexus.agent.tool_selection import ToolSelector
    from nexus.security.policy import PolicyEngine

    hub = FakeHub()
    read = ToolAnnotations(read_only_hint=True)
    extra = [_spec("core", "weather", read), _spec("schedules", "create", read)]
    extra += [_spec("filler", f"tool_{i}", read) for i in range(10)]
    hub._tools.update({s.qualified_name: s for s in extra})
    model = ScriptedModel(script=[AIMessage("ok"), AIMessage("ok")], seen=[])
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
        selector=ToolSelector(embeddings=None, top_k=1, threshold=5),
    )
    cfg: Any = {"configurable": {"thread_id": str(uuid.uuid4())}}
    msg = {"role": "user", "content": "Every weekday at 7:30 am, tell me the weather"}
    await agent.ainvoke({"messages": [msg], "steps": 0}, cfg)
    assert "core__weather" in model.bound[-1]
    assert "schedules__create" in model.bound[-1]

    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    msg = {"role": "user", "content": "Tell me the weather"}
    await agent.ainvoke({"messages": [msg], "steps": 0}, cfg)
    assert "schedules__create" not in model.bound[-1]
