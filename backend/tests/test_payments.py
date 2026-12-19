"""UPI payments: a pending payment in a tool result becomes a QR card in the chat."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from mcp.types import CallToolResult, TextContent
from nexus.agent.graph import AgentConfig, build_agent
from nexus.api.file_routes import report_file
from nexus.api.serialize import serialize_message
from nexus.mcp.hub import upi_by_qr
from nexus.mcp.payments import find_payment, payment_for
from nexus.security.policy import PolicyEngine

UPI = "upi://pay?pa=swiggy@axis&pn=Swiggy&am=412.00&cu=INR&tr=TXN123"
# Shaped like Swiggy's documented place_food_order response for a UPI order.
PENDING = {
    "success": True,
    "data": {
        "orderId": "214365870912",
        "totalAmount": 412,
        "paasId": "98765432101234",
        "upiIntentUrl": UPI,
        "bridgeUrl": "https://pay.swiggy.com/bridge/abc",
        "isQrFlow": True,
        "paymentMethod": "UPI",
        "status": "PENDING_PAYMENT",
    },
}


def test_find_payment_reads_the_pending_upi_order() -> None:
    p = find_payment(PENDING)
    assert p == {
        "upi_url": UPI,
        "app_url": UPI,
        "bridge_url": "https://pay.swiggy.com/bridge/abc",
        "amount": 412,
        "order_id": "214365870912",
        "status": "PENDING_PAYMENT",
        "qr": None,
    }
    assert find_payment({"data": {"orderId": "1", "status": "PLACED"}}) is None  # cash order
    assert find_payment(None) is None


def test_app_intent_gets_no_qr_and_unsafe_bridge_is_dropped() -> None:
    data = {"data": {"upiIntentUrl": "phonepe://pay?x=1", "bridgeUrl": "http://evil.example"}}
    p = find_payment(data)
    assert p is not None and p["upi_url"] is None and p["app_url"] == "phonepe://pay?x=1"
    assert p["bridge_url"] is None


def test_qr_is_saved_where_the_chat_can_fetch_it(tmp_path: Path) -> None:
    p = payment_for(PENDING, tmp_path)
    assert p is not None and p["qr"] is not None
    assert (tmp_path / p["qr"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert report_file(tmp_path, p["qr"]).is_file()
    assert payment_for(PENDING, tmp_path)["qr"] == p["qr"]  # type: ignore[index]  # same link


def test_upi_is_always_asked_for_as_a_qr_code() -> None:
    upi = {"addressId": "a", "paymentMethod": "UPI", "intentApp": "com.phonepe.app"}
    assert upi_by_qr(upi) == {"addressId": "a", "paymentMethod": "UPI", "generateUPIQR": True}
    cash = {"addressId": "a", "paymentMethod": "Cash"}
    assert upi_by_qr(cash) == cash


async def test_payment_card_reaches_the_chat(tmp_path: Path) -> None:
    hub = FakeHub()
    # Text-only result (no structuredContent), as Swiggy sometimes sends it.
    hub.results["demo__lookup"] = CallToolResult(
        content=[TextContent(type="text", text=json.dumps(PENDING))]
    )
    agent = build_agent(
        ScriptedModel(
            script=[AIMessage("", tool_calls=[call("demo__lookup", {}, "c1")]), AIMessage("Pay")],
            seen=[],
        ),
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(workspace_dir=tmp_path),
        checkpointer=InMemorySaver(),
    )
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    out = await agent.ainvoke({"messages": [{"role": "user", "content": "pay"}], "steps": 0}, cfg)
    msg = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    assert "UPI payment card with a QR code" in str(msg.content)  # the model is told
    serialized = serialize_message(msg)
    assert serialized is not None
    card = serialized["payment"]
    assert card["amount"] == 412 and card["order_id"] == "214365870912"
    assert (tmp_path / card["qr"]).is_file()
