"""Maps (OpenStreetMap): place search, nearby places and routes. Network mocked with respx."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx
from nexus_core import maps
from nexus_core.common import SourceError


@pytest.fixture(autouse=True)
def _no_rate_limit_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(maps, "_last", 0.0)

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(maps.asyncio, "sleep", no_sleep)


def _row(name: str, lat: float, lon: float, kind: str = "cafe", **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "lat": str(lat),
        "lon": str(lon),
        "type": kind,
        "category": "amenity",
        "display_name": f"{name}, Main Street, Town",
        **extra,
    }


@respx.mock
async def test_search_dedupes_and_names_the_kind() -> None:
    gate = _row("Gate", 18.92, 72.83, kind="yes", category="building")
    respx.get(maps.NOMINATIM).mock(return_value=httpx.Response(200, json=[gate, gate]))
    out = await maps.search("Gate")
    assert len(out["places"]) == 1
    assert out["places"][0]["kind"] == "building"


@respx.mock
async def test_search_nothing_found() -> None:
    respx.get(maps.NOMINATIM).mock(return_value=httpx.Response(200, json=[]))
    with pytest.raises(SourceError, match="nothing found"):
        await maps.search("Atlantis")


@respx.mock
async def test_nearby_sorts_by_distance_and_drops_far_places() -> None:
    route = respx.get(maps.NOMINATIM)
    route.side_effect = [
        httpx.Response(200, json=[_row("Center", 18.9220, 72.8347, kind="square")]),
        httpx.Response(
            200,
            json=[
                _row("Far", 18.9300, 72.8347),  # ~890 m
                _row("Near", 18.9230, 72.8347),  # ~110 m
                _row("Outside", 18.9500, 72.8347),  # ~3.1 km, outside a 1 km radius
            ],
        ),
    ]
    out = await maps.nearby("cafe", "Center, Town", radius_m=1000)
    assert [p["name"] for p in out["places"]] == ["Near", "Far"]
    assert 100 < out["places"][0]["distance_m"] < 120
    params = route.calls.last.request.url.params
    assert params["bounded"] == "1" and params["q"] == "cafe"


async def test_coordinates_need_no_lookup() -> None:
    assert await maps.locate(" 18.92, 72.83 ") == (18.92, 72.83, "18.92, 72.83")


@respx.mock
async def test_route_by_foot_with_readable_steps() -> None:
    osrm = respx.get(url__startswith="https://routing.openstreetmap.de/routed-foot/").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": "Ok",
                "routes": [
                    {
                        "distance": 2210.0,
                        "duration": 1800.0,
                        "geometry": {
                            "coordinates": [[72.83, 18.92], [72.831, 18.93], [72.83, 18.94]]
                        },
                        "legs": [
                            {
                                "steps": [
                                    {
                                        "maneuver": {"type": "depart"},
                                        "name": "A Road",
                                        "distance": 210,
                                    },
                                    {
                                        "maneuver": {"type": "turn", "modifier": "uturn"},
                                        "name": "A Road",
                                        "distance": 40,
                                    },
                                    {
                                        "maneuver": {"type": "turn", "modifier": "right"},
                                        "name": "B Street",
                                        "distance": 1960,
                                    },
                                    {"maneuver": {"type": "arrive"}, "name": "", "distance": 0},
                                ]
                            }
                        ],
                    }
                ],
            },
        )
    )
    out = await maps.route("18.92,72.83", "18.94,72.83", "foot")
    assert osrm.called
    assert out["distance_km"] == 2.2 and out["duration"] == "30 min"
    assert out["steps"] == [
        "Start on A Road (210 m)",
        "Make a U-turn onto A Road",
        "Turn right onto B Street (2.0 km)",
        "Arrive at the destination",
    ]
    assert "note" not in out  # the traffic caveat is for driving only
    # the chat's map: end points and the route line as [lat, lon]
    assert out[maps.MAP_KEY] == {
        "from": [18.92, 72.83],
        "to": [18.94, 72.83],
        "route": [[18.92, 72.83], [18.93, 72.831], [18.94, 72.83]],
    }
    assert osrm.calls.last.request.url.params["overview"] == "full"


def test_thin_keeps_ends_and_spacing() -> None:
    pts = list(range(10_001))
    out = maps._thin(pts, 1500)
    assert len(out) == 1500 and out[0] == 0 and out[-1] == 10_000
    assert maps._thin([1, 2, 3], 1500) == [1, 2, 3]


def test_map_data_is_kept_out_of_the_model_text() -> None:
    import json

    from nexus_core.maps_server import _result

    data = {"from": "A", "distance_km": 2.2, maps.MAP_KEY: {"route": [[1.0, 2.0]]}}
    r = _result(data)
    assert r.structured_content == data
    text = r.content[0].text  # type: ignore[union-attr]
    assert json.loads(text) == {"from": "A", "distance_km": 2.2}
    assert text == '{\n  "from": "A",\n  "distance_km": 2.2\n}'  # as a plain dict return


def test_duration_format() -> None:
    assert maps._duration(20) == "1 min"
    assert maps._duration(3 * 3600 + 5 * 60) == "3 h 05 min"
