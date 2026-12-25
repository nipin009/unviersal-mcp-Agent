"""Fit a long tool result into the model's limit without breaking its shape.

A list of files, mails or events is JSON. Cut in the middle of a string it is broken JSON, and a
model may go on writing it instead of answering: Gemini replied "]}" to "name the google docs I
have", because Drive returns long passages of every document's text. Long texts inside are
shortened instead, so every item keeps its name, date and link; items go only as a last resort."""

from __future__ import annotations

import json
from typing import Any

MIN_TEXT = 120  # characters every long text keeps
_MAX_WORD = 500  # links and ids have no spaces: whole up to here, half a link is useless
_NOTE_ROOM = 160  # kept free for the notes after the JSON


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _texts_cut(value: Any, limit: int) -> Any:
    if isinstance(value, dict):
        return {k: _texts_cut(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_texts_cut(v, limit) for v in value]
    if isinstance(value, str) and len(value) > limit:
        if len(value) <= _MAX_WORD and not any(c.isspace() for c in value):
            return value
        return f"{value[:limit]}…[{len(value) - limit} more chars]"
    return value


def _longest_list(value: Any) -> list[Any] | None:
    """The list that takes the most room, anywhere in the value."""
    best: tuple[int, list[Any]] | None = None
    todo = [value]
    while todo:
        v = todo.pop()
        if isinstance(v, list) and len(v) > 1:
            size = len(_dump(v))
            if best is None or size > best[0]:
                best = (size, v)
        if isinstance(v, dict | list):
            todo.extend(v.values() if isinstance(v, dict) else v)
    return best[1] if best else None


def _most(low: int, high: int, fits: Any) -> int:
    """The largest number in low..high that fits (low is taken for granted)."""
    while low < high:
        mid = (low + high + 1) // 2
        low, high = (mid, high) if fits(mid) else (low, mid - 1)
    return low


def shorten(text: str, max_chars: int) -> str:
    """`text` in at most about `max_chars`: JSON stays valid JSON, with a note after it that
    says what is missing; anything else is cut at the end."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars] + f"\n…[truncated {len(text) - max_chars} chars]"
    start = text.lstrip()
    if start[:1] not in ("{", "["):
        return cut
    try:
        value, end = json.JSONDecoder().raw_decode(start)
    except (ValueError, RecursionError):
        return cut
    rest = start[end:].strip()  # a note added earlier, or the text of another block
    room = max_chars - _NOTE_ROOM - (len(rest) + 1 if rest else 0)
    if room < max_chars // 2:
        return cut
    if len(whole := _dump(value)) <= room:  # only the spaces and line breaks were too much
        return f"{whole}\n{rest}" if rest else whole
    notes = ["[long texts are shortened; open an item to read all of it]"]

    limit = _most(MIN_TEXT, room, lambda n: len(_dump(_texts_cut(value, n))) <= room)
    value = _texts_cut(value, limit)
    if len(_dump(value)) > room:
        items = _longest_list(value)
        if items is None:
            return cut
        every = list(items)

        def fits(n: int) -> bool:
            items[:] = every[:n]
            return len(_dump(value)) <= room

        kept = _most(1, len(every), fits)
        if not fits(kept):
            return cut
        notes.append(f"[only the first {kept} of {len(every)} items are shown]")
    return "\n".join([_dump(value), *([rest] if rest else []), *notes])
