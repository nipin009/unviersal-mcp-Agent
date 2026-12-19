"""LangChain messages -> API JSON."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from nexus.agent.context import AT_KEY, is_note

TOOL_CONTENT_PREVIEW = 4000


def message_text(content: Any) -> str:
    """Text of a message whose content may be a string or a list of content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return str(content)


def tool_images(m: ToolMessage) -> list[str]:
    """Images the tool returned, saved for the chat (paths under the workspace)."""
    images = m.artifact.get("images") if isinstance(m.artifact, dict) else None
    return [i for i in images if isinstance(i, str)] if isinstance(images, list) else []


def tool_payment(m: ToolMessage) -> dict[str, Any] | None:
    """A pending UPI payment the tool started (QR card in the chat), if any."""
    payment = m.artifact.get("payment") if isinstance(m.artifact, dict) else None
    return payment if isinstance(payment, dict) else None


def tool_cards(m: ToolMessage) -> dict[str, Any] | None:
    """Result cards with photos (restaurants, dishes, products) the chat shows, if any."""
    cards = m.artifact.get("cards") if isinstance(m.artifact, dict) else None
    return cards if isinstance(cards, dict) else None


def tool_map(m: ToolMessage) -> dict[str, Any] | None:
    """Places or a route to draw on a map in the chat, if any."""
    map_ = m.artifact.get("map") if isinstance(m.artifact, dict) else None
    return map_ if isinstance(map_, dict) else None


def serialize_message(m: BaseMessage) -> dict[str, Any] | None:
    out = _serialize(m)
    if out is not None and (at := m.response_metadata.get(AT_KEY)):
        out["at"] = at  # when it joined the conversation; older messages have none
    return out


def _serialize(m: BaseMessage) -> dict[str, Any] | None:
    if isinstance(m, HumanMessage):
        text = message_text(m.content)
        if is_note(m):  # internal notes to the model are not shown
            return None
        return {"id": m.id, "role": "user", "content": text}
    if isinstance(m, AIMessage):
        return {
            "id": m.id,
            "role": "assistant",
            "content": message_text(m.content),
            "tool_calls": [
                {"id": c["id"], "name": c["name"], "args": c["args"]} for c in m.tool_calls
            ],
        }
    if isinstance(m, ToolMessage):
        text = message_text(m.content)
        return {
            "id": m.id,
            "role": "tool",
            "images": tool_images(m),
            "payment": tool_payment(m),
            "cards": tool_cards(m),
            "map": tool_map(m),
            "tool_call_id": m.tool_call_id,
            "name": m.name,
            "status": m.status,
            "content": text[:TOOL_CONTENT_PREVIEW],
            "truncated": len(text) > TOOL_CONTENT_PREVIEW,
        }
    return None


def serialize_messages(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    return [s for m in messages if (s := serialize_message(m)) is not None]
