"""Weather from Open-Meteo (free, no key): place-name lookup, then current conditions and a
daily forecast in the place's own time zone."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Literal

from nexus_core.common import SourceError, get_json

GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"

# WMO weather interpretation codes used by Open-Meteo.
CONDITIONS = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "freezing fog",
    51: "light drizzle",
    53: "drizzle",
    55: "heavy drizzle",
    56: "light freezing drizzle",
    57: "freezing drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    77: "snow grains",
    80: "light showers",
    81: "showers",
    82: "violent showers",
    85: "light snow showers",
    86: "snow showers",
    95: "thunderstorm",
    96: "thunderstorm with light hail",
    99: "thunderstorm with hail",
}
_CURRENT = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,"
    "wind_speed_10m"
)
MIN_DAYS = 3  # always include tomorrow and the day after, whatever was asked
_DAILY = (
    "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
    "precipitation_probability_max,wind_speed_10m_max,sunrise,sunset"
)


# Not a place: qwen3:8b passed "your location" for "weather tomorrow", got "no place found",
# then picked a city itself (Mumbai, from the time zone) and answered without saying so.
_NO_PLACE = re.compile(
    r"^\s*(?:"
    r"(?:the\s+)?(?:(?:user'?s?|your|my|current|local|this|unknown)\s+)+"
    r"(?:location|place|city|town|area|region|position)"
    r"|here|unknown|n/?a|none|location"
    r")?\s*$",
    re.IGNORECASE,
)
ASK = (
    "No place was given. Do not guess one: ask the user which city they mean, unless they "
    "named one earlier in the conversation."
)


async def find_place(location: str) -> dict[str, Any]:
    """Best match for "City", "City, Country" or "City, Region". The geocoder searches names
    only, so the part after the first comma is used to choose among same-named places."""
    if _NO_PLACE.match(location):
        raise SourceError(ASK)
    name, _, hint = location.partition(",")
    data = await get_json(
        GEOCODE, {"name": name.strip(), "count": 10, "language": "en", "format": "json"}
    )
    results = data.get("results") or []
    if not results:
        raise SourceError(
            f"no place called {name.strip()!r} found; try the city name only. If the user "
            "named no place, ask them which city instead of guessing."
        )
    hint = hint.strip().lower()
    if hint:
        for r in results:
            fields = (r.get("country"), r.get("country_code"), r.get("admin1"), r.get("admin2"))
            if any(f and hint in str(f).lower() for f in fields):
                return dict(r)
    return dict(results[0])


async def forecast(
    location: str, days: int = 3, units: Literal["metric", "imperial"] = "metric"
) -> dict[str, Any]:
    place = await find_place(location)
    params: dict[str, Any] = {
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "current": _CURRENT,
        "daily": _DAILY,
        "timezone": "auto",
        "forecast_days": max(days, MIN_DAYS),
    }
    if units == "imperial":
        params |= {
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
        }
    data = await get_json(FORECAST, params)
    cur, cu = data.get("current", {}), data.get("current_units", {})
    daily, du = data.get("daily", {}), data.get("daily_units", {})
    label = ", ".join(
        str(p) for p in (place.get("name"), place.get("admin1"), place.get("country")) if p
    )
    return {
        "location": label,
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "timezone": data.get("timezone"),
        "units": {
            "temperature": cu.get("temperature_2m"),
            "precipitation": du.get("precipitation_sum"),
            "wind_speed": "mph" if units == "imperial" else cu.get("wind_speed_10m"),
        },
        "current": {
            "time": cur.get("time"),
            "conditions": CONDITIONS.get(cur.get("weather_code"), "unknown"),
            "temperature": cur.get("temperature_2m"),
            "feels_like": cur.get("apparent_temperature"),
            "humidity_percent": cur.get("relative_humidity_2m"),
            "precipitation": cur.get("precipitation"),
            "wind_speed": cur.get("wind_speed_10m"),
        },
        "daily": [
            {
                "day": _day_label(d, i),
                "date": d,
                "conditions": CONDITIONS.get(_at(daily, "weather_code", i), "unknown"),
                "temperature_max": _at(daily, "temperature_2m_max", i),
                "temperature_min": _at(daily, "temperature_2m_min", i),
                "precipitation": _at(daily, "precipitation_sum", i),
                "precipitation_chance_percent": _at(daily, "precipitation_probability_max", i),
                "wind_speed_max": _at(daily, "wind_speed_10m_max", i),
                "sunrise": _at(daily, "sunrise", i),
                "sunset": _at(daily, "sunset", i),
            }
            for i, d in enumerate(daily.get("time", []))
        ],
        "source": "Open-Meteo (open-meteo.com)",
    }


def _day_label(date: str, index: int) -> str:
    """'today', 'tomorrow', then the weekday: the forecast starts today in the place's zone."""
    if index < 2:
        return ("today", "tomorrow")[index]
    try:
        return dt.date.fromisoformat(date).strftime("%A")
    except ValueError:
        return date


def _at(series: dict[str, Any], key: str, i: int) -> Any:
    values = series.get(key) or []
    return values[i] if i < len(values) else None
