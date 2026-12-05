"""Timezone math and free-slot finding (deterministic helpers for scheduling)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class TimeError(ValueError):
    """Invalid user input (bad timezone, unparsable timestamp, ...)."""


def tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise TimeError(f"unknown timezone {name!r}; use an IANA name like 'Asia/Kolkata'") from exc


def parse_dt(value: str, default_tz: ZoneInfo) -> datetime:
    """Parse ISO-8601; naive values are interpreted in `default_tz`."""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TimeError(f"cannot parse datetime {value!r}; use ISO-8601") from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=default_tz)


def now_in(timezone: str, compare_to: str | None = None) -> dict[str, str]:
    z = tz(timezone)
    now = datetime.now(z)
    out = {
        "timezone": timezone,
        "iso": now.isoformat(timespec="seconds"),
        "date": now.date().isoformat(),
        "weekday": now.strftime("%A"),
        "utc_offset": now.strftime("%z"),
    }
    if compare_to:
        other = now.astimezone(tz(compare_to))
        out[f"time_in_{compare_to}"] = other.isoformat(timespec="seconds")
        out["difference"] = _difference(timezone, now, compare_to, other)
    return out


def convert(value: str, from_tz: str, to_tz: str) -> dict[str, str]:
    dt = parse_dt(value, tz(from_tz))
    out = dt.astimezone(tz(to_tz))
    return {
        "input": dt.isoformat(timespec="minutes"),
        "output": out.isoformat(timespec="minutes"),
        "to_timezone": to_tz,
        "weekday": out.strftime("%A"),
        # Precomputed so callers (small LLMs especially) never do offset arithmetic.
        "difference": _difference(to_tz, out, from_tz, dt),
    }


def _difference(a_name: str, a: datetime, b_name: str, b: datetime) -> str:
    delta = ((a.utcoffset() or timedelta()) - (b.utcoffset() or timedelta())).total_seconds() / 3600
    if delta == 0:
        return f"{a_name} and {b_name} are on the same time"
    hours = f"{abs(delta):g} hour{'s' if abs(delta) != 1 else ''}"
    return f"{a_name} is {hours} {'ahead of' if delta > 0 else 'behind'} {b_name}"


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime


def _merge(intervals: list[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for iv in sorted(intervals, key=lambda i: i.start):
        if merged and iv.start <= merged[-1].end:
            last = merged[-1]
            merged[-1] = Interval(last.start, max(last.end, iv.end))
        else:
            merged.append(iv)
    return merged


def find_common_slots(
    busy: list[dict[str, str]],
    window_start: str,
    window_end: str,
    duration_minutes: int,
    timezone: str,
    workday_start: str = "09:00",
    workday_end: str = "18:00",
    include_weekends: bool = False,
    max_results: int = 10,
) -> list[dict[str, str]]:
    """Free slots of `duration_minutes` inside the window, avoiding all busy intervals."""
    if duration_minutes <= 0:
        raise TimeError("duration_minutes must be positive")
    z = tz(timezone)
    ws, we = parse_dt(window_start, z), parse_dt(window_end, z)
    if we <= ws:
        raise TimeError("window_end must be after window_start")
    day_open, day_close = _clock(workday_start), _clock(workday_end)

    blocked = _merge([Interval(parse_dt(b["start"], z), parse_dt(b["end"], z)) for b in busy if b])
    need = timedelta(minutes=duration_minutes)
    slots: list[dict[str, str]] = []

    day: date = ws.astimezone(z).date()
    while day <= we.astimezone(z).date() and len(slots) < max_results:
        if include_weekends or day.weekday() < 5:
            open_ = max(datetime.combine(day, day_open, z), ws)
            close = min(datetime.combine(day, day_close, z), we)
            cursor = open_
            for b in blocked:
                if b.end <= cursor or b.start >= close:
                    continue
                if b.start - cursor >= need:
                    slots.append(_slot(cursor, b.start, need))
                cursor = max(cursor, b.end)
            if close - cursor >= need:
                slots.append(_slot(cursor, close, need))
        day += timedelta(days=1)
    return slots[:max_results]


def _clock(value: str) -> time:
    """Accept 'HH:MM' or a full ISO datetime (models often send one) and keep the time."""
    try:
        return time.fromisoformat(value)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).time().replace(tzinfo=None)
    except ValueError as exc:
        raise TimeError(f"workday bound {value!r} must be HH:MM") from exc


def _slot(start: datetime, end: datetime, need: timedelta) -> dict[str, str]:
    return {
        "suggested_start": start.isoformat(timespec="minutes"),
        "suggested_end": (start + need).isoformat(timespec="minutes"),
        "free_from": start.isoformat(timespec="minutes"),
        "free_until": end.isoformat(timespec="minutes"),
    }
