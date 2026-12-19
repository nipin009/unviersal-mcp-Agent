"""Swiggy servers: declared with OAuth, and the real policy asks before anything that commits
the user's account (an order, a booking, a payment)."""

from __future__ import annotations

from mcp.types import ToolAnnotations
from nexus.config import REPO_ROOT
from nexus.mcp.config import load_config
from nexus.mcp.hub import ToolSpec, qualify
from nexus.security.policy import Approval, PolicyEngine, Risk

SERVERS = {
    "swiggy-food": "https://mcp.swiggy.com/food",
    "swiggy-instamart": "https://mcp.swiggy.com/im",
    "swiggy-dineout": "https://mcp.swiggy.com/dineout",
    "swiggy-scenes": "https://mcp.swiggy.com/scenes",
}


def spec(server: str, name: str, read_only: bool = False) -> ToolSpec:
    ann = ToolAnnotations(read_only_hint=True) if read_only else None
    return ToolSpec(server, name, qualify(server, name), name, {"type": "object"}, ann)


def test_swiggy_servers_are_declared() -> None:
    servers = {s.name: s for s in load_config(REPO_ROOT / "config" / "mcp_servers.yaml", env={})}
    for name, url in SERVERS.items():
        s = servers[name]
        assert s.url == url and s.auth == "oauth" and s.transport == "http"
        assert "report_error" in s.exclude_tools and s.core_tools
        assert s.upi_qr  # UPI is paid by a QR code shown in the chat
    pay = {
        "swiggy-food": "place_food_order",
        "swiggy-instamart": "checkout",
        "swiggy-dineout": "book_table",
        "swiggy-scenes": "place_event_order",
    }
    for name, tool in pay.items():
        assert servers[name].hide_params[tool] == ["intentApp", "generateUPIQR"]


def test_swiggy_policy() -> None:
    policy = PolicyEngine.from_file(REPO_ROOT / "config" / "policy.yaml")
    commits = [
        ("swiggy-food", "place_food_order"),
        ("swiggy-food", "confirm_order"),
        ("swiggy-instamart", "checkout"),
        ("swiggy-dineout", "book_table"),
        ("swiggy-scenes", "place_event_order"),
    ]
    for server, tool in commits:  # even if the server claimed they were read-only
        d = policy.decide(spec(server, tool, read_only=True))
        assert (d.risk, d.approval) == (Risk.DESTRUCTIVE, Approval.ALWAYS), tool
    for server, tool in [
        ("swiggy-food", "update_food_cart"),
        ("swiggy-instamart", "update_cart"),
        ("swiggy-scenes", "create_event_cart"),
    ]:
        d = policy.decide(spec(server, tool, read_only=True))
        assert (d.risk, d.approval) == (Risk.WRITE, Approval.ASK), tool
    for server, tool in [
        ("swiggy-food", "search_restaurants"),
        ("swiggy-food", "get_addresses"),
        ("swiggy-instamart", "your_go_to_items"),
        ("swiggy-dineout", "get_available_slots"),
        ("swiggy-scenes", "discover_events"),
    ]:
        d = policy.decide(spec(server, tool))
        assert (d.risk, d.approval) == (Risk.READ, Approval.AUTO), tool
    # a tool Swiggy adds later, unannotated, is treated as destructive
    assert policy.decide(spec("swiggy-food", "new_tool")).approval == Approval.ALWAYS
