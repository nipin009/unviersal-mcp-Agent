"""What the model sees of a conversation: turn boundaries, internal notes, rolling summary.

The checkpointed state keeps every message (the UI shows full history). Before each LLM call
`ContextWindow.prepare` returns only what fits the token budget: a running summary of older
turns plus the most recent turns verbatim. Cuts happen only at user-message boundaries, so an
AI tool call is never separated from its tool results. The summary is updated incrementally and
checkpointed (`summary`, `summary_upto`), so each part of the conversation is summarized once.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig

from nexus.mcp.shorten import shorten
from nexus.observability.logging import get_logger

log = get_logger(__name__)

NOTE_KEY = "nexus_note"
# When a message joined the conversation (ISO 8601, UTC), kept in response_metadata: shown in
# the UI, never sent to the model (no provider puts response_metadata in the prompt).
AT_KEY = "nexus_at"
# Keeps helper LLM calls (summary, plan, reflection, memory) out of the UI token stream.
NOSTREAM: RunnableConfig = {"tags": ["nostream"]}
CHARS_PER_TOKEN = 3.5


def note(text: str) -> HumanMessage:
    """An instruction from the system to the model, sent in the user role (small models follow
    those best) but never shown in the UI and never treated as the start of a user turn."""
    return HumanMessage(text, additional_kwargs={NOTE_KEY: True})


def is_note(m: AnyMessage) -> bool:
    if not isinstance(m, HumanMessage):
        return False
    if m.additional_kwargs.get(NOTE_KEY):
        return True
    # Checkpoints written before notes were marked used this prefix.
    return isinstance(m.content, str) and m.content.startswith("[system] ")


def is_user_message(m: AnyMessage) -> bool:
    return isinstance(m, HumanMessage) and not is_note(m)


def turn_start(messages: Sequence[AnyMessage]) -> int:
    """Index of the user message that started the current turn (0 if none)."""
    for i in range(len(messages) - 1, -1, -1):
        if is_user_message(messages[i]):
            return i
    return 0


def current_turn(messages: Sequence[AnyMessage]) -> list[AnyMessage]:
    return list(messages[turn_start(messages) :])


def text_of(m: AnyMessage) -> str:
    c = m.content
    if isinstance(c, str):
        return c
    return "".join(
        b if isinstance(b, str) else str(b.get("text", "")) for b in c if isinstance(b, str | dict)
    )


def estimate_tokens(messages: Sequence[AnyMessage]) -> int:
    chars = 0
    for m in messages:
        chars += len(text_of(m)) + 16
        if isinstance(m, AIMessage) and m.tool_calls:
            chars += len(json.dumps([c["args"] for c in m.tool_calls], default=str))
    return int(chars / CHARS_PER_TOKEN)


def render_transcript(messages: Sequence[AnyMessage], tool_chars: int = 600) -> str:
    lines = []
    for m in messages:
        if is_note(m):
            continue
        if isinstance(m, HumanMessage):
            lines.append(f"USER: {text_of(m)}")
        elif isinstance(m, AIMessage):
            if text := text_of(m).strip():
                lines.append(f"ASSISTANT: {text}")
            for c in m.tool_calls:
                lines.append(
                    f"ASSISTANT CALLED {c['name']}({json.dumps(c['args'], default=str)[:300]})"
                )
        elif isinstance(m, ToolMessage):
            body = text_of(m)
            if len(body) > tool_chars:
                body = body[:tool_chars] + " …"
            lines.append(f"TOOL {m.name} ({m.status}): {body}")
    return "\n".join(lines)


SUMMARY_PROMPT = """You maintain the running memory of a conversation between a user and an \
AI assistant that uses tools. Update the summary with the new part of the conversation.

Keep: the user's goals and requests, decisions and preferences stated, concrete facts obtained \
from tools that may be needed later (IDs, file paths, URLs, names, numbers, dates), what has been \
completed and what is still pending. Drop small talk and raw tool output. Write at most 250 \
words, as compact bullet points. Output only the updated summary.

Current summary:
{summary}

New part of the conversation:
{transcript}"""


@dataclass
class Prepared:
    messages: list[AnyMessage]
    summary: str | None
    updates: dict[str, Any]


class ContextWindow:
    def __init__(
        self, model: BaseChatModel | None, budget_tokens: int, tool_keep_chars: int = 1500
    ):
        self.model = model
        self.budget = budget_tokens
        self.tool_keep_chars = tool_keep_chars
        # Summaries already written, by (previous summary, ids of the part summarized). A run
        # stopped after summarizing loses its state update; the next message (or the after-turn
        # work) then finds the summary here instead of spending 10-20 s writing it again.
        self._written: OrderedDict[tuple[str, tuple[str, ...]], str] = OrderedDict()

    async def prepare(
        self, state: dict[str, Any], model: BaseChatModel | None = None, *, at: float = 1.0
    ) -> Prepared:
        """`model` overrides the summarizing model (the conversation's chosen model). Older turns
        are summarized once the window exceeds `at` x the budget: after a reply this runs with
        a lower `at`, so the next message rarely has to wait for a summary."""
        summarizer = model or self.model
        messages: list[AnyMessage] = state["messages"]
        summary: str | None = state.get("summary")
        start = min(state.get("summary_upto", 0), len(messages))
        window = messages[start:]
        updates: dict[str, Any] = {}

        if summarizer is not None and estimate_tokens(window) > self.budget * at:
            cut = self._cut_point(messages, start)
            if cut > start:
                try:
                    summary = await self._summarize(summarizer, summary, messages[start:cut])
                    updates = {"summary": summary, "summary_upto": cut}
                    log.info("context_summarized", messages=cut - start, upto=cut)
                    window = messages[cut:]
                except Exception as exc:  # summarizer failure must not break the run
                    log.warning("context_summary_failed", error=str(exc)[:200])

        if estimate_tokens(window) > self.budget:
            window = self._shrink_tool_results(window)
        return Prepared(window, summary, updates)

    def _cut_point(self, messages: list[AnyMessage], start: int) -> int:
        """Earliest user-turn boundary that leaves the remainder within ~40% of the budget, but
        never past the start of the current turn. Summarizing well below the budget makes it
        rare: every summary rewrites the start of the conversation, which a local model must
        then read again."""
        current = turn_start(messages)
        boundaries = [i for i in range(start + 1, current + 1) if is_user_message(messages[i])]
        target = int(self.budget * 0.4)
        for b in boundaries:  # earliest boundary that is enough keeps the most context
            if estimate_tokens(messages[b:]) <= target:
                return b
        return boundaries[-1] if boundaries else start

    async def _summarize(
        self, model: BaseChatModel, summary: str | None, part: list[AnyMessage]
    ) -> str:
        ids = tuple(m.id or "" for m in part)
        key = (summary or "", ids) if all(ids) else None
        if key is not None and (known := self._written.get(key)) is not None:
            self._written.move_to_end(key)
            log.info("context_summary_reused", messages=len(part))
            return known
        text = await self._write_summary(model, summary, part)
        if key is not None:
            self._written[key] = text
            while len(self._written) > 256:
                self._written.popitem(last=False)
        return text

    async def _write_summary(
        self, model: BaseChatModel, summary: str | None, part: list[AnyMessage]
    ) -> str:
        prompt = SUMMARY_PROMPT.format(
            summary=summary or "(empty)", transcript=render_transcript(part)[:24_000]
        )
        result = await model.with_config(NOSTREAM).ainvoke([HumanMessage(prompt)])
        text = text_of(result).strip()
        if not text:
            raise ValueError("empty summary")
        return text[:4000]

    def _shrink_tool_results(self, window: list[AnyMessage]) -> list[AnyMessage]:
        """Within one huge turn, truncate all but the two latest tool results (copies only)."""
        tool_idx = [i for i, m in enumerate(window) if isinstance(m, ToolMessage)]
        keep = set(tool_idx[-2:])
        out: list[AnyMessage] = []
        for i, m in enumerate(window):
            if (
                isinstance(m, ToolMessage)
                and i not in keep
                and len(text_of(m)) > self.tool_keep_chars
            ):
                body = shorten(text_of(m), self.tool_keep_chars)
                out.append(
                    m.model_copy(update={"content": body + "\n…[older tool output truncated]"})
                )
            else:
                out.append(m)
        return out


def summary_note(summary: str) -> HumanMessage:
    """The running summary, as a note at the start of the conversation. Kept out of the system
    prompt: the system prompt and the tool definitions then stay the same when the summary
    changes, and a local model server keeps them cached."""
    return note(
        "[Summary of the earlier part of this conversation]\n"
        + summary.strip()
        + "\nThe messages that follow are the most recent part of the conversation."
    )
