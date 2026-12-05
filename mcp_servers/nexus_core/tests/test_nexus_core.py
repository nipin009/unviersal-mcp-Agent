from __future__ import annotations

import pytest
from mcp import Client
from nexus_core import timeutils
from nexus_core.fetch import FetchError, assert_public_url, html_to_markdown


def test_find_common_slots_avoids_busy_and_respects_hours() -> None:
    slots = timeutils.find_common_slots(
        busy=[
            {"start": "2026-12-07T10:00", "end": "2026-12-07T11:30"},
            {"start": "2026-12-07T11:00", "end": "2026-12-07T12:00"},  # overlaps
            {"start": "2026-12-07T14:00", "end": "2026-12-07T17:30"},
        ],
        window_start="2026-12-07T00:00",
        window_end="2026-12-07T23:59",
        duration_minutes=60,
        timezone="Asia/Kolkata",
    )
    assert [(s["free_from"][11:16], s["free_until"][11:16]) for s in slots] == [
        ("09:00", "10:00"),
        ("12:00", "14:00"),
    ]
    assert (slots[1]["suggested_start"][11:16], slots[1]["suggested_end"][11:16]) == (
        "12:00",
        "13:00",
    )


def test_workday_bounds_accept_datetimes() -> None:
    slots = timeutils.find_common_slots(
        [],
        "2026-12-07T00:00",
        "2026-12-07T23:00",
        30,
        "UTC",
        workday_start="2026-12-07T10:00",
        workday_end="2026-12-07T11:00",
    )
    assert slots[0]["free_from"][11:16] == "10:00" and slots[0]["free_until"][11:16] == "11:00"


def test_find_common_slots_skips_weekends() -> None:
    slots = timeutils.find_common_slots([], "2026-12-05T00:00", "2026-12-06T23:00", 30, "UTC")
    assert slots == []  # Sat + Sun


def test_time_errors() -> None:
    with pytest.raises(timeutils.TimeError):
        timeutils.tz("Nowhere/City")
    with pytest.raises(timeutils.TimeError):
        timeutils.convert("not a date", "UTC", "UTC")


def test_html_to_markdown_strips_chrome() -> None:
    html = (
        "<html><head><title>T</title><script>x()</script></head><body><nav>menu</nav>"
        "<main><h1>Hello</h1><p>See <a href='/docs'>docs</a></p></main></body></html>"
    )
    title, md = html_to_markdown(html, "https://example.com/a/")
    assert title == "T" and "# Hello" in md and "https://example.com/docs" in md
    assert "menu" not in md and "x()" not in md


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost:8080/",
        "http://169.254.169.254/latest",
        "file:///etc/passwd",
        "http://[::1]/",
    ],
)
async def test_ssrf_guard(url: str) -> None:
    with pytest.raises(FetchError):
        await assert_public_url(url)


async def test_server_lists_annotated_tools_and_prompts() -> None:
    from nexus_core.server import mcp

    async with Client(mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert tools["notes_delete"].annotations.destructive_hint is True
        assert tools["time_now"].annotations.read_only_hint is True
        # every write tool must say whether it is destructive (unset = destructive per spec)
        for t in tools.values():
            assert t.annotations.read_only_hint or t.annotations.destructive_hint is not None, (
                t.name
            )
        r = await c.call_tool(
            "time_convert",
            {
                "datetime_iso": "2026-12-07T09:00",
                "from_timezone": "UTC",
                "to_timezone": "Asia/Kolkata",
            },
        )
        assert not r.is_error and r.structured_content["output"].startswith("2026-12-07T14:30")
        prompts = {p.name for p in (await c.list_prompts()).prompts}
        assert {"research_report", "meeting_scheduler", "daily_briefing"} <= prompts


@pytest.mark.integration
async def test_notes_roundtrip_against_postgres() -> None:
    from nexus_core.server import mcp

    async with Client(mcp) as c:
        saved = await c.call_tool("notes_save", {"title": "pytest zebra", "content": "quokka"})
        nid = saved.structured_content["id"]
        found = await c.call_tool("notes_search", {"query": "quokka"})
        assert any(n["id"] == nid for n in found.structured_content["result"])
        assert not (await c.call_tool("notes_delete", {"note_id": nid})).is_error
        assert (await c.call_tool("notes_get", {"note_id": nid})).is_error
