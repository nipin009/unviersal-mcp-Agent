"""maps: places, addresses, nearby search and routes from OpenStreetMap (free, no key).
Every tool only reads public data."""

from __future__ import annotations

from typing import Annotated, Any

import pydantic_core
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from nexus_core import __version__, maps
from nexus_core.common import READ_WEB, SourceError, run

mcp = MCPServer(
    name="maps",
    version=__version__,
    instructions=(
        "Maps (OpenStreetMap): find a place or address, places of a kind near a location, and "
        "routes with distance and travel time by car, bike or foot. Give the distance and time "
        "from the tool's result; never estimate them yourself."
    ),
)


def _result(data: dict[str, Any]) -> CallToolResult:
    """The result as the model reads it (the same JSON text as a plain dict return), with the
    map data (route line, end points) only in the structured content the chat draws from."""
    text = {k: v for k, v in data.items() if k != maps.MAP_KEY}
    return CallToolResult(
        content=[
            TextContent(
                type="text", text=pydantic_core.to_json(text, fallback=str, indent=2).decode()
            )
        ],
        structured_content=data,
    )


Location = Annotated[
    str,
    Field(min_length=1, description="Address, place name with its city, or 'lat,lon'"),
]


@mcp.tool(annotations=READ_WEB)
async def place_search(
    query: Annotated[
        str, Field(min_length=1, description="Place or address, e.g. 'Eiffel Tower, Paris'")
    ],
    limit: Annotated[int, Field(ge=1, le=10)] = 5,
) -> dict[str, Any]:
    """Find a place or an address on the map: its full address, kind and coordinates."""
    try:
        return await maps.search(query, limit)
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_WEB)
async def nearby_places(
    what: Annotated[
        str, Field(min_length=1, description="Kind of place: cafe, pharmacy, atm, hotel, ...")
    ],
    location: Location,
    radius_m: Annotated[int, Field(ge=100, le=10_000, description="Search radius, metres")] = 1500,
) -> dict[str, Any]:
    """Places of a kind near a location (cafes, restaurants, pharmacies, ATMs, hospitals,
    hotels, ...), nearest first, each with its address and straight-line distance."""
    try:
        return await maps.nearby(what, location, radius_m)
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_WEB)
async def directions(
    origin: Location,
    destination: Location,
    mode: Annotated[maps.Mode, Field(description="'car' (default), 'bike' or 'foot'")] = "car",
) -> CallToolResult:
    """Route between two places: road distance, travel time and turn-by-turn steps, by car,
    bike or foot. Use it for "how far" and "how long does it take" questions."""
    try:
        return _result(await maps.route(origin, destination, mode))
    except SourceError as exc:
        raise ToolError(str(exc)) from exc


def main() -> None:
    run(mcp, port=8768)


if __name__ == "__main__":
    main()
