"""Result cards with photos, built from Swiggy search and menu results."""

from __future__ import annotations

import json
import uuid

from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from mcp.types import CallToolResult, TextContent
from nexus.agent.graph import AgentConfig, build_agent
from nexus.api.serialize import serialize_message
from nexus.mcp.cards import MAX_CARDS, cards_for
from nexus.security.policy import PolicyEngine

IMG = "https://media-assets.swiggy.com/swiggy/image/upload/abc"

RESTAURANTS = {
    "success": True,
    "data": {
        "restaurants": [
            {
                "id": "742509",
                "name": "The Pizza Bakery",
                "cuisines": ["Pizzas", "Italian"],
                "avgRating": 4.3,
                "costForTwo": "₹700 for two",
                "distanceKm": 5.9,
                "deliveryTimeRange": "30-35 MINS",
                "imageUrl": IMG,
                "availabilityStatus": "OPEN",
            },
            {"id": "2", "name": "Late Night Pizza (Ad)", "availabilityStatus": "CLOSED"},
            {"id": "3", "name": "GOPIZZA (Ad)", "imageUrl": IMG},
        ],
        "dishes": [],
        "query": "pizza",
    },
}


def test_restaurants() -> None:
    cards = cards_for("swiggy-food", RESTAURANTS)
    assert cards is not None and cards["kind"] == "restaurants"
    first, closed, ad = cards["items"]
    assert ad["title"] == "GOPIZZA" and ad["badge"] == "Ad" and "(Ad)" not in ad["pick"]
    assert first["title"] == "The Pizza Bakery" and first["image"] == IMG
    assert first["rating"] == "4.3" and first["price"] == "₹700 for two"
    assert first["meta"] == ["30-35 MINS", "5.9 km"] and first["subtitle"] == "Pizzas, Italian"
    assert first["pick"] == "Show me the menu of The Pizza Bakery"
    assert closed["badge"] == "Closed" and not closed["available"] and closed["image"] is None


def test_menu_search_dishes() -> None:
    data = {
        "data": {
            "items": [
                {
                    "name": "Farmhouse Pizza",
                    "price": 459,
                    "isVeg": True,
                    "menu_item_id": "m1",
                    "inStock": 1,
                    "restaurant_name": "Domino's Pizza",
                    "imageUrl": IMG,
                    "isBestseller": True,
                },
                {"name": "Chicken Dominator", "price": 599, "isVeg": False, "inStock": 0},
            ],
            "query": "pizza",
            "totalItems": 2,
            "hasMore": False,
        }
    }
    cards = cards_for("swiggy-food", data)
    assert cards is not None and cards["kind"] == "dishes"
    veg, chicken = cards["items"]
    assert veg["price"] == "₹459" and veg["veg"] is True and veg["badge"] == "Bestseller"
    assert veg["pick"] == "Add Farmhouse Pizza (₹459) from Domino's Pizza to my cart"
    assert chicken["veg"] is False and chicken["badge"] == "Sold out"


def test_restaurant_menu_puts_photos_first() -> None:
    data = {
        "data": {
            "restaurant": {"id": "r", "name": "MOJO Pizza"},
            "categories": [
                {"title": "Sides", "items": [{"id": "s", "name": "Garlic Bread", "price": 99}]},
                {
                    "title": "Pizzas",
                    "subcategories": [
                        {
                            "title": "Veg",
                            "items": [{"id": "p", "name": "Margherita", "imageUrl": IMG}],
                        }
                    ],
                },
            ],
            "totalCategories": 2,
        }
    }
    cards = cards_for("swiggy-food", data)
    assert cards is not None
    assert [c["title"] for c in cards["items"]] == ["Margherita", "Garlic Bread"]
    assert cards["items"][0]["subtitle"] == "MOJO Pizza"


def test_instamart_products() -> None:
    data = {
        "data": {
            "products": [
                {
                    "displayName": "Amul Taaza Toned Milk",
                    "brand": "Amul",
                    "inStock": True,
                    "isAvail": True,
                    "productId": "p1",
                    "variations": [
                        {
                            "skuId": "s1",
                            "spinId": "x",
                            "quantityDescription": "500 ml",
                            "displayName": "Amul Taaza Toned Milk",
                            "price": {"mrp": 30, "offerPrice": 28},
                            "isInStockAndAvailable": True,
                            "imageUrl": IMG,
                            "sla": {"value": "10", "unit": "MINS"},
                        }
                    ],
                }
            ]
        }
    }
    cards = cards_for("swiggy-instamart", data)
    assert cards is not None and cards["kind"] == "products"
    [milk] = cards["items"]
    assert milk["price"] == "₹28" and milk["meta"] == ["MRP ₹30"] and milk["badge"] == "10 MINS"
    assert milk["subtitle"] == "Amul · 500 ml"
    assert milk["pick"] == "Add Amul Taaza Toned Milk (500 ml) to my Instamart cart"


def test_dineout_restaurants() -> None:
    data = {
        "data": {
            "restaurants": [
                {
                    "id": "d1",
                    "name": "Toscano",
                    "cuisine": ["Italian"],
                    "locality": "HSR Layout",
                    "area": "HSR",
                    "rating": {"value": "4.5", "count": 900},
                    "costForTwo": "₹2,000 for two",
                    "imageUrl": IMG,
                    "offers": [{"offerTitle": "Flat 20% off"}],
                }
            ]
        }
    }
    cards = cards_for("swiggy-dineout", data)
    assert cards is not None
    [place] = cards["items"]
    assert place["rating"] == "4.5" and place["meta"] == ["HSR Layout", "Flat 20% off"]
    assert place["pick"] == "Show free table slots at Toscano"


def test_no_cards_without_photos_or_for_other_servers() -> None:
    no_photos = {"data": {"restaurants": [{"name": "A"}, {"name": "B"}]}}
    assert cards_for("swiggy-food", no_photos) is None
    assert cards_for("maps", RESTAURANTS) is None
    assert cards_for("swiggy-food", None) is None
    unsafe = {"data": {"restaurants": [{"name": "A", "imageUrl": "javascript:alert(1)"}]}}
    assert cards_for("swiggy-food", unsafe) is None
    many = {"data": {"restaurants": [{"name": f"R{i}", "imageUrl": IMG} for i in range(30)]}}
    assert len(cards_for("swiggy-food", many)["items"]) == MAX_CARDS  # type: ignore[index]


async def test_cards_reach_the_chat() -> None:
    hub = FakeHub()
    hub.results["demo__lookup"] = CallToolResult(
        content=[TextContent(type="text", text="found pizza places")],
        structured_content=RESTAURANTS,
    )
    agent = build_agent(
        ScriptedModel(
            script=[AIMessage("", tool_calls=[call("demo__lookup", {}, "c1")]), AIMessage("ok")],
            seen=[],
        ),
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    out = await agent.ainvoke({"messages": [{"role": "user", "content": "pizza"}], "steps": 0}, cfg)
    msg = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    # demo is not a Swiggy server: no cards; the model's text is unchanged either way
    assert serialize_message(msg)["cards"] is None  # type: ignore[index]
    assert str(msg.content) == "found pizza places"
    assert json.dumps(RESTAURANTS)  # the structured data stays in the artifact
    assert msg.artifact["structured"] == RESTAURANTS


def test_swiggy_tool_result_carries_cards() -> None:
    from nexus.agent.graph import _result_text

    result = CallToolResult(
        content=[TextContent(type="text", text="2 restaurants")], structured_content=RESTAURANTS
    )
    text, shown = _result_text(result, 1000, None, "swiggy-food__search_restaurants")
    assert text == "2 restaurants" and shown["payment"] is None
    assert shown["cards"]["items"][0]["title"] == "The Pizza Bakery"
    msg = ToolMessage(text, tool_call_id="c", name="n", artifact={"structured": None, **shown})
    assert serialize_message(msg)["cards"]["kind"] == "restaurants"  # type: ignore[index]
