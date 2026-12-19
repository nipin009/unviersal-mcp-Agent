"""Maps from OpenStreetMap (free, no key): Nominatim finds places and addresses, and the
FOSSGIS OSRM servers compute routes by car, bike or foot.

Nominatim's usage policy allows at most one request per second from an application, so
requests are spaced here (results are also cached by the hub, see config/mcp_servers.yaml).
Car times are typical travel times without live traffic.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from typing import Any, Literal

from nexus_core.common import SourceError, get_json

NOMINATIM = "https://nominatim.openstreetmap.org/search"
ROUTER = "https://routing.openstreetmap.de/routed-{profile}/route/v1/driving/{coords}"
PROFILES = {"car": "car", "bike": "bike", "foot": "foot"}
SOURCE = "OpenStreetMap contributors (ODbL)"
MAP_KEY = "_map"  # structured-only data for drawing the map in the chat

Mode = Literal["car", "bike", "foot"]
_COORDS = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
_lock = asyncio.Lock()
_last = 0.0


async def _nominatim(params: dict[str, Any]) -> list[dict[str, Any]]:
    global _last
    async with _lock:  # one request per second
        wait = _last + 1.0 - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            data = await get_json(
                NOMINATIM, {"format": "jsonv2", "accept-language": "en", **params}
            )
        finally:
            _last = time.monotonic()
    return data if isinstance(data, list) else []


def _place(r: dict[str, Any], origin: tuple[float, float] | None = None) -> dict[str, Any]:
    lat, lon = float(r["lat"]), float(r["lon"])
    address = r.get("display_name", "")
    out: dict[str, Any] = {
        "name": r.get("name") or address.split(",")[0],
        "address": address,
        "kind": _kind(r),
        "lat": round(lat, 6),
        "lon": round(lon, 6),
    }
    if origin is not None:
        out["distance_m"] = round(distance_m(origin, (lat, lon)))
    return out


def _kind(r: dict[str, Any]) -> str:
    kind = str(r.get("type", ""))
    if kind in ("", "yes"):  # e.g. building=yes
        kind = str(r.get("category", ""))
    return kind.replace("_", " ")


def _unique(places: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out = []
    for p in places:
        if (key := (p["name"], p["address"])) not in seen:
            seen.add(key)
            out.append(p)
    return out


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in metres."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


async def search(query: str, limit: int = 5) -> dict[str, Any]:
    rows = await _nominatim({"q": query, "limit": limit})
    if not rows:
        raise SourceError(f"nothing found for {query!r}; try a simpler name or add the city")
    return {"places": _unique([_place(r) for r in rows]), "source": SOURCE}


async def locate(location: str) -> tuple[float, float, str]:
    """Coordinates and a label for "lat,lon", an address or a place name."""
    if m := _COORDS.match(location):
        return float(m.group(1)), float(m.group(2)), location.strip()
    rows = await _nominatim({"q": location, "limit": 1})
    if not rows:
        raise SourceError(f"could not find {location!r}; try a simpler name or add the city")
    return float(rows[0]["lat"]), float(rows[0]["lon"]), rows[0].get("display_name", location)


async def nearby(what: str, location: str, radius_m: int = 1500, limit: int = 8) -> dict[str, Any]:
    lat, lon, label = await locate(location)
    dlat = radius_m / 111_320
    dlon = radius_m / (111_320 * max(math.cos(math.radians(lat)), 0.01))
    box = f"{lon - dlon},{lat + dlat},{lon + dlon},{lat - dlat}"
    rows = await _nominatim({"q": what, "viewbox": box, "bounded": 1, "limit": 40})
    places = sorted((_place(r, (lat, lon)) for r in rows), key=lambda p: p["distance_m"])
    places = [p for p in _unique(places) if p["distance_m"] <= radius_m * 1.05][:limit]
    if not places:
        raise SourceError(
            f"no {what!r} found within {radius_m} m of {label}; try a larger radius_m or "
            "another word (e.g. 'cafe', 'pharmacy', 'atm', 'hospital')"
        )
    return {"near": label, "radius_m": radius_m, "places": places, "source": SOURCE}


def _thin(points: list[Any], limit: int) -> list[Any]:
    """At most `limit` points, evenly spaced, keeping both ends (long routes)."""
    if len(points) <= limit:
        return points
    step = (len(points) - 1) / (limit - 1)
    return [points[round(i * step)] for i in range(limit)]


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{max(minutes, 1)} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def _step(s: dict[str, Any]) -> str | None:
    m = s.get("maneuver", {})
    kind, modifier = m.get("type", ""), m.get("modifier", "")
    road = s.get("name") or s.get("ref") or ""
    if kind == "depart":
        text = "Start" + (f" on {road}" if road else "")
    elif modifier == "uturn":
        text = "Make a U-turn" + (f" onto {road}" if road else "")
    elif kind == "arrive":
        return "Arrive at the destination"
    elif kind in ("roundabout", "rotary"):
        text = f"At the roundabout take exit {m.get('exit', '')}".rstrip() + (
            f" onto {road}" if road else ""
        )
    else:
        verb = {"continue": "Continue", "new name": "Continue", "merge": "Merge"}.get(kind, "Turn")
        text = f"{verb} {modifier}".rstrip() + (f" onto {road}" if road else "")
    dist = s.get("distance", 0)
    if dist >= 50:
        text += f" ({dist / 1000:.1f} km)" if dist >= 1000 else f" ({round(dist, -1):.0f} m)"
    return text


async def route(origin: str, destination: str, mode: Mode = "car") -> dict[str, Any]:
    a = await locate(origin)
    b = await locate(destination)
    url = ROUTER.format(profile=PROFILES[mode], coords=f"{a[1]},{a[0]};{b[1]},{b[0]}")
    data = await get_json(url, {"overview": "full", "geometries": "geojson", "steps": "true"})
    routes = data.get("routes") or []
    if data.get("code") != "Ok" or not routes:
        raise SourceError(f"no {mode} route found between these places")
    r = routes[0]
    steps = [
        t for leg in r.get("legs", []) for s in leg.get("steps", []) if (t := _step(s)) is not None
    ]
    if len(steps) > 25:  # long trips: the major moves only
        steps = [*steps[:12], f"… {len(steps) - 24} more steps …", *steps[-12:]]
    out: dict[str, Any] = {
        "from": a[2],
        "to": b[2],
        "mode": mode,
        "distance_km": round(r["distance"] / 1000, 1),
        "duration": _duration(r["duration"]),
        "straight_line_km": round(distance_m(a[:2], b[:2]) / 1000, 1),
        "steps": steps,
        "source": SOURCE,
    }
    # For the chat's map only (kept out of the text the model reads, see maps_server.py).
    line = (r.get("geometry") or {}).get("coordinates") or []
    out[MAP_KEY] = {
        "from": [round(a[0], 6), round(a[1], 6)],
        "to": [round(b[0], 6), round(b[1], 6)],
        "route": [[round(lat, 5), round(lon, 5)] for lon, lat in _thin(line, 1500)],
    }
    if mode == "car":
        out["note"] = (
            "duration assumes free-flowing traffic (no live traffic data); in cities and at "
            "busy times driving usually takes noticeably longer"
        )
    return out
