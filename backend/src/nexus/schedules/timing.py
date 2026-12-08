"""When a schedule runs next. A schedule is a time of day ("08:00") on a set of weekdays, in
the user's time zone; daylight-saving changes keep the local time."""

from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
NAMED = {
    "daily": WEEKDAYS,
    "every day": WEEKDAYS,
    "weekdays": WEEKDAYS[:5],
    "weekends": WEEKDAYS[5:],
}
_TIME = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", re.I)


class ScheduleError(ValueError):
    """Invalid schedule input; the message says how to fix it."""


def parse_time(text: str) -> str:
    """'8', '8:30', '08:30', '8pm', '8:30 PM' -> 'HH:MM' (24-hour)."""
    m = _TIME.match(text)
    if not m:
        raise ScheduleError(f"time {text!r} is not a time of day like '08:00' or '6:30 pm'")
    hour, minute, half = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if half:
        if not 1 <= hour <= 12:
            raise ScheduleError(f"time {text!r}: with am/pm the hour must be 1-12")
        hour = hour % 12 + (12 if half == "pm" else 0)
    if hour > 23 or minute > 59:
        raise ScheduleError(f"time {text!r} is out of range")
    return f"{hour:02d}:{minute:02d}"


def parse_days(text: str) -> str:
    """'daily' | 'weekdays' | 'weekends' | days like 'mon,wed,fri' or 'Monday and Friday' ->
    a normalized comma list of three-letter days (or the named set)."""
    key = " ".join(text.lower().split())
    if key in NAMED:
        return "weekdays" if key == "weekdays" else "weekends" if key == "weekends" else "daily"
    found = []
    for word in re.split(r"[\s,;/&+]+|\band\b", key):
        word = word.strip()
        if not word:
            continue
        day = next((d for d in WEEKDAYS if word.startswith(d)), None)
        if day is None:
            raise ScheduleError(
                f"days {text!r}: use 'daily', 'weekdays', 'weekends' or day names like 'mon,thu'"
            )
        if day not in found:
            found.append(day)
    if not found:
        raise ScheduleError("days is empty")
    found.sort(key=WEEKDAYS.index)
    if found == WEEKDAYS:
        return "daily"
    return ",".join(found)


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError(f"unknown time zone {name!r} (use e.g. 'Asia/Kolkata')") from exc


def day_set(days: str) -> set[int]:
    names = NAMED.get(days) or days.split(",")
    return {WEEKDAYS.index(d) for d in names}


def next_run(at_time: str, days: str, timezone: str, after: dt.datetime) -> dt.datetime:
    """The first run strictly after `after` (aware), as an aware UTC datetime."""
    tz = zone(timezone)
    hour, minute = map(int, at_time.split(":"))
    allowed = day_set(days)
    local = after.astimezone(tz)
    for offset in range(8):
        day = local.date() + dt.timedelta(days=offset)
        if day.weekday() not in allowed:
            continue
        candidate = dt.datetime.combine(day, dt.time(hour, minute), tzinfo=tz)
        # A time skipped by a DST jump doesn't exist: fold it onto the real clock.
        candidate = candidate.astimezone(dt.UTC).astimezone(tz)
        if candidate > local:
            return candidate.astimezone(dt.UTC)
    raise AssertionError("unreachable: every week has an allowed day")


def describe(at_time: str, days: str) -> str:
    label = {"daily": "every day", "weekdays": "every weekday", "weekends": "every weekend day"}
    when = label.get(days) or "every " + ", ".join(d.capitalize() for d in days.split(","))
    return f"{when} at {at_time}"
