"""When a schedule runs next. A schedule is a time of day ("08:00") on a set of weekdays, or
once on a date (days = "once"), in the user's time zone; daylight-saving changes keep the
local time."""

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
ONCE = "once"
_TIME = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", re.I)
_IN = re.compile(r"^\s*in\s+(\d+|an?|one)\s*(minutes?|mins?|m|hours?|hrs?|h)\s*$", re.I)
_DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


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


def relative_time(text: str, now: dt.datetime) -> dt.datetime | None:
    """'in 20 minutes' / 'in 2 hours' / 'in an hour' -> that moment (aware); else None."""
    m = _IN.match(text)
    if not m:
        return None
    n = 1 if m.group(1).lower() in ("a", "an", "one") else int(m.group(1))
    unit = m.group(2).lower()
    delta = dt.timedelta(hours=n) if unit.startswith("h") else dt.timedelta(minutes=n)
    if not dt.timedelta(minutes=1) <= delta <= dt.timedelta(days=7):
        raise ScheduleError(f"{text!r}: use between 1 minute and 7 days")
    return now + delta


def parse_date(text: str, at_time: str, timezone: str, now: dt.datetime) -> dt.date:
    """'today' | 'tomorrow' | a weekday name (the next one; today if the time is still ahead)
    | 'YYYY-MM-DD' -> the local date of a one-time run."""
    tz = zone(timezone)
    local = now.astimezone(tz)
    key = " ".join(text.lower().replace("next ", "").replace("this ", "").split())
    hour, minute = map(int, at_time.split(":"))

    def ahead(day: dt.date) -> bool:
        return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=tz) > local

    if key in ("", "today"):
        return local.date()
    if key == "tomorrow":
        return local.date() + dt.timedelta(days=1)
    if key in ("day after tomorrow", "the day after tomorrow"):
        return local.date() + dt.timedelta(days=2)
    day_name = next((i for i, d in enumerate(_DAY_NAMES) if d.startswith(key[:3])), None)
    if len(key) >= 3 and day_name is not None and _DAY_NAMES[day_name].startswith(key):
        for offset in range(8):
            day = local.date() + dt.timedelta(days=offset)
            if day.weekday() == day_name and ahead(day):
                return day
    try:
        return dt.date.fromisoformat(key)
    except ValueError:
        raise ScheduleError(
            f"date {text!r}: use 'today', 'tomorrow', a weekday name or YYYY-MM-DD"
        ) from None


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError(f"unknown time zone {name!r} (use e.g. 'Asia/Kolkata')") from exc


def day_set(days: str) -> set[int]:
    names = NAMED.get(days) or days.split(",")
    return {WEEKDAYS.index(d) for d in names}


def at_local(day: dt.date, at_time: str, timezone: str) -> dt.datetime:
    """`at_time` on `day` in the zone, as aware UTC (a time skipped by DST moves forward)."""
    tz = zone(timezone)
    hour, minute = map(int, at_time.split(":"))
    local = dt.datetime.combine(day, dt.time(hour, minute), tzinfo=tz)
    return local.astimezone(dt.UTC)


def next_run(
    at_time: str, days: str, timezone: str, after: dt.datetime, on_date: dt.date | None = None
) -> dt.datetime | None:
    """The first run strictly after `after` (aware), as an aware UTC datetime; None for a
    one-time schedule whose moment has passed."""
    if days == ONCE:
        if on_date is None:
            return None
        when = at_local(on_date, at_time, timezone)
        return when if when > after else None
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


def describe(at_time: str, days: str, on_date: dt.date | None = None) -> str:
    if days == ONCE:
        return f"once on {on_date:%a %d %b %Y} at {at_time}" if on_date else f"once at {at_time}"
    label = {"daily": "every day", "weekdays": "every weekday", "weekends": "every weekend day"}
    when = label.get(days) or "every " + ", ".join(d.capitalize() for d in days.split(","))
    return f"{when} at {at_time}"
