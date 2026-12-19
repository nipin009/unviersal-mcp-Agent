"""UPI payments a tool started (Swiggy's place_food_order / checkout / book_table /
place_event_order return status PENDING_PAYMENT with a `upi://pay?...` link). Claude and
ChatGPT show Swiggy's own payment widget; Nexus shows a card instead: a QR code drawn from the
link (any UPI app can scan it), the amount, and a button that opens a UPI app on a phone.

The QR goes under workspace/reports/images like the images tools return (`mcp/images.py`)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import segno
import structlog

log = structlog.get_logger(__name__)

_AMOUNT_KEYS = ("totalAmount", "billToPay", "amount", "cartTotal", "toPay", "grandTotal")
_ORDER_KEYS = ("orderId", "order_id")
_MAX_URL = 2000


def _walk(data: Any) -> list[dict[str, Any]]:
    """Every dict in the (nested) structured result, outermost first."""
    out: list[dict[str, Any]] = []
    stack = [data]
    while stack:
        node = stack.pop(0)
        if isinstance(node, dict):
            out.append(node)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


def _first(nodes: list[dict[str, Any]], keys: tuple[str, ...]) -> Any:
    for node in nodes:
        for key in keys:
            value = node.get(key)
            if isinstance(value, (str, int, float)) and not isinstance(value, bool) and value != "":
                return value
    return None


def find_payment(structured: Any) -> dict[str, Any] | None:
    """The pending UPI payment in a tool's structured result, or None."""
    nodes = _walk(structured)
    upi = next(
        (
            n["upiIntentUrl"]
            for n in nodes
            if isinstance(n.get("upiIntentUrl"), str) and n["upiIntentUrl"].strip()
        ),
        None,
    )
    if upi is None:
        return None
    upi = upi.strip()
    bridge = next((n["bridgeUrl"] for n in nodes if isinstance(n.get("bridgeUrl"), str)), None)
    payment: dict[str, Any] = {
        # A upi://pay link is the standard UPI QR payload; an app-specific intent
        # (phonepe://..., intent://...) only opens that app, so it gets no QR.
        "upi_url": upi if upi.lower().startswith("upi://") and len(upi) <= _MAX_URL else None,
        "app_url": upi,
        "bridge_url": bridge if bridge and bridge.startswith("https://") else None,
        "amount": _first(nodes, _AMOUNT_KEYS),
        "order_id": _first(nodes, _ORDER_KEYS),
        "status": _first(nodes, ("status",)),
        "qr": None,
    }
    return payment


def save_qr(upi_url: str, workspace: Path) -> str | None:
    """A PNG QR code of `upi_url`; returns its path relative to `workspace`."""
    rel = f"reports/images/upi-{hashlib.sha256(upi_url.encode()).hexdigest()[:24]}.png"
    path = workspace / rel
    try:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            segno.make(upi_url, error="m").save(str(path), kind="png", scale=8, border=3)
    except (OSError, ValueError) as exc:
        log.warning("upi_qr_not_saved", error=str(exc))
        return None
    return rel


def payment_for(structured: Any, workspace: Path | None) -> dict[str, Any] | None:
    """The pending payment with its QR code saved (when the link is a upi://pay link)."""
    payment = find_payment(structured)
    if payment is not None and payment["upi_url"] and workspace is not None:
        payment["qr"] = save_qr(payment["upi_url"], workspace)
    return payment


NOTE = (
    "[Nexus is showing the user a UPI payment card with a QR code and an 'Open in UPI app' "
    "button. Tell them to scan it or tap the button and pay, and that the order is not placed "
    "until the payment succeeds. Do not paste the payment link.]"
)
