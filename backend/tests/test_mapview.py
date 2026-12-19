"""Maps in the chat: places and routes from the maps server, with Google Maps links."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from nexus.mcp.mapview import MAX_POINTS, map_for


def test_places_are_numbered_points_with_google_links() -> None:
    data = {
        "near": "Haralur, Bengaluru",
        "places": [
            {"name": "Cafe A", "address": "1 Main Rd, Bengaluru", "lat": 12.9, "lon": 77.66},
            {"name": "No coords"},
            {"name": "Cafe B", "address": "2 Main Rd", "lat": 12.91, "lon": 77.67},
        ],
    }
    m = map_for("maps", data)
    assert m is not None and m["kind"] == "places" and m["route"] is None
    assert [p["label"] for p in m["points"]] == ["Cafe A", "Cafe B"]
    url = urlparse(m["points"][0]["google_url"])
    assert url.netloc == "www.google.com" and url.path == "/maps/search/"
    assert parse_qs(url.query) == {"api": ["1"], "query": ["Cafe A 12.9,77.66"]}
    many = {"places": [{"name": str(i), "lat": 1.0, "lon": 2.0} for i in range(30)]}
    assert len(map_for("maps", many)["points"]) == MAX_POINTS  # type: ignore[index]


def test_route_has_line_ends_and_google_directions() -> None:
    data = {
        "from": "Haralur, Bengaluru, Karnataka",
        "to": "Koramangala, Bengaluru",
        "mode": "bike",
        "distance_km": 9.4,
        "duration": "31 min",
        "_map": {
            "from": [12.9, 77.66],
            "to": [12.93, 77.62],
            "route": [[12.9, 77.66], [12.92, 77.64], [12.93, 77.62]],
        },
    }
    m = map_for("maps", data)
    assert m is not None and m["kind"] == "route"
    assert [p["label"] for p in m["points"]] == ["Haralur", "Koramangala"]
    assert m["route"] == [[12.9, 77.66], [12.92, 77.64], [12.93, 77.62]]
    assert m["summary"] == "9.4 km · 31 min"
    q = parse_qs(urlparse(m["google_url"]).query)
    assert q == {
        "api": ["1"],
        "origin": ["12.9,77.66"],
        "destination": ["12.93,77.62"],
        "travelmode": ["bicycling"],
    }


def test_nothing_for_other_servers_or_bad_data() -> None:
    assert map_for("swiggy-food", {"places": [{"lat": 1.0, "lon": 2.0}]}) is None
    assert map_for("maps", {"places": []}) is None
    assert map_for("maps", {"places": [{"lat": 500, "lon": 2}]}) is None
    assert map_for("maps", {"_map": {"from": [1, 2]}}) is None
    assert map_for("maps", None) is None
