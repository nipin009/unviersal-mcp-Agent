"""Result cards: what a search or menu tool found, shown in the chat with photos (Swiggy
restaurants, dishes, menus, Instamart products, Dineout restaurants).

The model keeps reading the tool's text; the cards are built here from the structured result
(the model would not copy photo links reliably, and they would cost prompt tokens). Each card
carries `pick`: the line the chat puts in the message box when the user clicks it."""

from __future__ import annotations

from typing import Any

MAX_CARDS = 12
_RUPEE = "₹"


def _image(value: Any) -> str | None:
    return value if isinstance(value, str) and value.startswith("https://") else None


def _str(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _price(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _str(value)
    # Swiggy Food prices are rupees (199) or paise in some menus (19900); both are shown as sent.
    return f"{_RUPEE}{value:g}"


def _rating(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("value")
    text = _str(value)
    return None if text in (None, "0", "0.0", "--") else text


def _data(structured: Any) -> dict[str, Any] | None:
    if not isinstance(structured, dict):
        return None
    data = structured.get("data", structured)
    return data if isinstance(data, dict) else None


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _food_restaurants(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cards = []
    for r in rows:
        name = _str(r.get("name"))
        if not name:
            continue
        ad = name.endswith("(Ad)")  # Swiggy marks sponsored listings in the name
        name = name.removesuffix("(Ad)").strip()
        open_ = str(r.get("availabilityStatus", "OPEN")).upper() != "CLOSED"
        cards.append(
            {
                "id": _str(r.get("id")),
                "title": name,
                "subtitle": ", ".join(str(c) for c in r.get("cuisines") or [])[:80] or None,
                "image": _image(r.get("imageUrl")),
                "rating": _rating(r.get("avgRating")),
                "price": _str(r.get("costForTwo")),
                "meta": [
                    m
                    for m in (
                        _str(r.get("deliveryTimeRange")),
                        f"{r['distanceKm']:g} km"
                        if isinstance(r.get("distanceKm"), (int, float))
                        else None,
                        _str(r.get("offer")),
                    )
                    if m
                ],
                "veg": r.get("veg") if isinstance(r.get("veg"), bool) else None,
                "badge": ("Ad" if ad else None) if open_ else "Closed",
                "available": open_,
                "pick": f"Show me the menu of {name}",
            }
        )
    return cards


def _dish(
    d: dict[str, Any], restaurant: str | None, *, cart: str = "cart"
) -> dict[str, Any] | None:
    name = _str(d.get("name"))
    if not name:
        return None
    restaurant = restaurant or _str(d.get("restaurant_name") or d.get("restaurantName"))
    price = _price(d.get("price"))
    stock = d.get("inStock")
    available = stock is None or bool(stock)
    pick = f"Add {name}"
    if price:
        pick += f" ({price})"
    if restaurant:
        pick += f" from {restaurant}"
    return {
        "id": _str(d.get("menu_item_id") or d.get("id")),
        "title": name,
        "subtitle": restaurant,
        "image": _image(d.get("imageUrl")),
        "rating": _rating(d.get("rating")),
        "price": price,
        "meta": [],
        "veg": d.get("isVeg") if isinstance(d.get("isVeg"), bool) else None,
        "badge": "Bestseller" if d.get("isBestseller") else (None if available else "Sold out"),
        "available": available,
        "pick": f"{pick} to my {cart}",
    }


def _menu_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    restaurant = _str((data.get("restaurant") or {}).get("name"))
    cards: list[dict[str, Any]] = []
    stack = _dicts(data.get("categories"))
    while stack and len(cards) < MAX_CARDS * 2:
        cat = stack.pop(0)
        stack[:0] = _dicts(cat.get("subcategories"))
        for item in _dicts(cat.get("items")):
            if card := _dish(item, restaurant):
                cards.append(card)
    # Dishes with photos first (menus list many without), keeping the menu's order otherwise.
    return sorted(cards, key=lambda c: c["image"] is None)


def _products(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cards = []
    for p in rows:
        variations = _dicts(p.get("variations"))
        v = next((x for x in variations if x.get("isInStockAndAvailable")), None) or (
            variations[0] if variations else {}
        )
        name = _str(p.get("displayName") or v.get("displayName"))
        if not name:
            continue
        price: dict[str, Any] = v["price"] if isinstance(v.get("price"), dict) else {}
        offer, mrp = price.get("offerPrice"), price.get("mrp")
        size = _str(v.get("quantityDescription"))
        available = bool(p.get("inStock", True)) and bool(v.get("isInStockAndAvailable", True))
        sla: dict[str, Any] = v["sla"] if isinstance(v.get("sla"), dict) else {}
        cards.append(
            {
                "id": _str(v.get("skuId") or p.get("productId")),
                "title": name,
                "subtitle": " · ".join(x for x in (_str(p.get("brand")), size) if x) or None,
                "image": _image(v.get("imageUrl")),
                "rating": _rating(v.get("rating")),
                "price": _price(offer if offer is not None else mrp),
                "meta": [f"MRP {_price(mrp)}"]
                if isinstance(mrp, (int, float)) and isinstance(offer, (int, float)) and mrp > offer
                else [],
                "veg": None,
                "badge": (
                    f"{sla.get('value')} {sla.get('unit', '')}".strip()
                    if available and sla.get("value")
                    else (None if available else "Out of stock")
                ),
                "available": available,
                "pick": f"Add {name}{f' ({size})' if size else ''} to my Instamart cart",
            }
        )
    return cards


def _dineout(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cards = []
    for r in rows:
        name = _str(r.get("name"))
        if not name:
            continue
        offers = _dicts(r.get("offers"))
        cards.append(
            {
                "id": _str(r.get("id")),
                "title": name,
                "subtitle": ", ".join(str(c) for c in r.get("cuisine") or [])[:80] or None,
                "image": _image(r.get("imageUrl")),
                "rating": _rating(r.get("rating")),
                "price": _str(r.get("costForTwo")),
                "meta": [
                    m
                    for m in (
                        _str(r.get("locality") or r.get("area")),
                        _str(r.get("distance")),
                        _str(offers[0].get("offerTitle")) if offers else None,
                    )
                    if m
                ],
                "veg": None,
                "badge": None,
                "available": True,
                "pick": f"Show free table slots at {name}",
            }
        )
    return cards


def cards_for(server: str, structured: Any) -> dict[str, Any] | None:
    """{kind, title, items} for a Swiggy search or menu result, or None."""
    if not server.startswith("swiggy-"):
        return None
    data = _data(structured)
    if data is None:
        return None
    kind, items = "", []
    if server == "swiggy-dineout":
        kind, items = "restaurants", _dineout(_dicts(data.get("restaurants")))
    elif server == "swiggy-instamart":
        rows = _dicts(data.get("products")) or _dicts(data.get("similarProducts"))
        kind, items = "products", _products(rows)
    elif isinstance(data.get("restaurant"), dict) and "categories" in data:
        kind, items = "dishes", _menu_items(data)
    elif data.get("items") is not None:  # search_menu
        kind = "dishes"
        items = [c for d in _dicts(data.get("items")) if (c := _dish(d, None))]
    else:  # search_restaurants: restaurants and/or matching dishes
        dishes = [c for d in _dicts(data.get("dishes")) if (c := _dish(d, None))]
        restaurants = _food_restaurants(_dicts(data.get("restaurants")))
        kind, items = (
            ("dishes", dishes) if dishes and not restaurants else ("restaurants", restaurants)
        )
    items = items[:MAX_CARDS]
    if not items or not any(c["image"] for c in items):
        return None  # nothing to show beyond what the answer says
    return {"kind": kind, "items": items}
