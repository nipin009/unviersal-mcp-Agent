"""Maps in the chat: the places or the route a `maps` tool found, drawn on an OpenStreetMap map
(free, no key), with links that open the same place or route in Google Maps (Google's
documented Maps URLs: free, no key).

Built from the structured result: the model keeps reading the tool's text."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

MAX_POINTS = 10
MAX_ROUTE = 2000
_MODES = {"car": "driving", "bike": "bicycling", "foot": "walking"}


def _coord(value: Any) -> tuple[float, float] | None:
    if (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
    ):
        lat, lon = float(value[0]), float(value[1])
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    return None


def google_place_url(lat: float, lon: float, name: str | None = None) -> str:
    query = f"{name} {lat},{lon}" if name else f"{lat},{lon}"
    return "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": query})


def google_route_url(a: tuple[float, float], b: tuple[float, float], mode: str) -> str:
    params = {
        "api": 1,
        "origin": f"{a[0]},{a[1]}",
        "destination": f"{b[0]},{b[1]}",
        "travelmode": _MODES.get(mode, "driving"),
    }
    return "https://www.google.com/maps/dir/?" + urlencode(params)


def _places(data: dict[str, Any]) -> dict[str, Any] | None:
    points = []
    for p in data.get("places") or []:
        if not isinstance(p, dict):
            continue
        at = _coord([p.get("lat"), p.get("lon")])
        if at is None:
            continue
        name = str(p.get("name") or "")[:80] or None
        points.append(
            {
                "lat": at[0],
                "lon": at[1],
                "label": name or f"{at[0]:.4f}, {at[1]:.4f}",
                "detail": str(p.get("address") or "")[:160] or None,
                "google_url": google_place_url(at[0], at[1], name),
            }
        )
        if len(points) == MAX_POINTS:
            break
    if not points:
        return None
    return {"kind": "places", "points": points, "route": None, "google_url": None}


def _route(data: dict[str, Any]) -> dict[str, Any] | None:
    m = data.get("_map")
    if not isinstance(m, dict):
        return None
    a, b = _coord(m.get("from")), _coord(m.get("to"))
    if a is None or b is None:
        return None
    line = [c for p in (m.get("route") or [])[:MAX_ROUTE] if (c := _coord(p)) is not None]
    mode = str(data.get("mode") or "car")
    summary = " · ".join(
        str(x)
        for x in (
            f"{data['distance_km']} km" if data.get("distance_km") is not None else None,
            data.get("duration"),
        )
        if x
    )
    start = str(data.get("from") or "Start").split(",")[0][:80]
    end = str(data.get("to") or "Destination").split(",")[0][:80]
    return {
        "kind": "route",
        "points": [
            {"lat": a[0], "lon": a[1], "label": start, "detail": None, "google_url": None},
            {"lat": b[0], "lon": b[1], "label": end, "detail": None, "google_url": None},
        ],
        "route": [list(c) for c in line] or [list(a), list(b)],
        "mode": mode,
        "summary": summary or None,
        "google_url": google_route_url(a, b, mode),
    }


def map_for(server: str, structured: Any) -> dict[str, Any] | None:
    """What to draw for a `maps` tool result: numbered places, or a route; else None."""
    if server != "maps" or not isinstance(structured, dict):
        return None
    if "_map" in structured:
        return _route(structured)
    return _places(structured)
