"""Extract durable memories from a finished turn (runs in the background, after the reply).

A cheap regex gate skips turns that clearly carry nothing personal ("what's 2+2"). Otherwise the
LLM sees the user's messages, the final answer and the user's related existing memories, and
returns structured operations: add new memories, rewrite outdated ones, delete ones the user
retracted. Secrets are never stored.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from pydantic import BaseModel, Field

from nexus.agent.context import NOSTREAM, is_user_message, text_of
from nexus.memory.store import Memory, MemoryStore
from nexus.observability.logging import get_logger
from nexus.security.redact import _SECRET_VALUE

log = get_logger(__name__)

MAX_ADDS = 5
MAX_LEN = 300

# Turns worth examining: self-disclosure, preferences, standing instructions, explicit asks.
_GATE = re.compile(
    r"\b(remember|forget|don'?t forget|note that|keep in mind|from now on|going forward|in future|"
    r"always|never|prefer|i like|i love|i hate|i dislike|i don'?t like|i want you to|"
    r"call me|my name|i am|i'm|i work|i live|i'm based|my (?:wife|husband|partner|son|daughter|"
    r"team|manager|boss|company|job|role|email|timezone|time zone|birthday|address|favou?rite)|"
    r"we use|our (?:team|company|stack|repo))\b",
    re.IGNORECASE,
)
_SECRET_WORDS = re.compile(r"\b(password|passcode|pin|otp|api key|secret|token|cvv|ssn)\b", re.I)


class NewMemory(BaseModel):
    text: str = Field(
        description="One self-contained fact in third person, e.g. 'User prefers metric units.'"
    )
    kind: Literal["fact", "preference", "instruction"]


class MemoryUpdate(BaseModel):
    id: str
    text: str


class MemoryOps(BaseModel):
    add: list[NewMemory] = Field(default_factory=list)
    update: list[MemoryUpdate] = Field(default_factory=list)
    delete: list[str] = Field(default_factory=list, description="ids of memories to remove")


PROMPT = """You manage the long-term memory an AI assistant keeps about its user. Read the \
latest exchange and output memory operations as JSON.

Store durable information about the user that will help in future conversations:
- identity and context: name, role, employer, team, location/timezone, people they mention
- preferences: style, formats, tools, units, diet, language, schedule
- standing instructions: "always ...", "never ...", "from now on ..."
- anything the user explicitly asks you to remember.
Write each memory as one short third-person sentence starting with "User", one fact per memory.

Never store: one-off task details, content of documents/emails/web pages, what the assistant \
said, guesses, or secrets (passwords, codes, keys, card or account numbers).

Example. USER: "remember I'm allergic to nuts and call me Sam" ->
{{"add": [{{"text": "User is allergic to nuts.", "kind": "fact"}},
          {{"text": "User wants to be called Sam.", "kind": "preference"}}],
  "update": [], "delete": []}}
Example. Existing "a1: User lives in Pune." USER: "I moved to Delhi" ->
{{"add": [], "update": [{{"id": "a1", "text": "User lives in Delhi."}}], "delete": []}}
Example. Existing "b2: User drinks coffee." USER: "forget the coffee thing, I quit" ->
{{"add": [], "update": [], "delete": ["b2"]}}
Example. USER: "what's the capital of Peru?" -> {{"add": [], "update": [], "delete": []}}

Existing memories (id: text). Do not add duplicates of these. If the exchange changes one, put \
it in "update" with its id; if the user asks to forget one, put its id in "delete":
{existing}

Latest exchange:
{exchange}"""


def should_extract(user_text: str) -> bool:
    return bool(_GATE.search(user_text))


def _safe(text: str) -> bool:
    return bool(text.strip()) and not _SECRET_VALUE.search(text) and not _SECRET_WORDS.search(text)


class MemoryWriter:
    def __init__(self, model: BaseChatModel, store: MemoryStore) -> None:
        self.model = model
        self.store = store

    async def process(
        self, user_id: str | None, thread_id: str | None, turn: Sequence[AnyMessage]
    ) -> MemoryOps:
        user_text = "\n".join(text_of(m) for m in turn if is_user_message(m)).strip()
        if not user_text or not should_extract(user_text):
            return MemoryOps()
        answer = next(
            (text_of(m) for m in reversed(turn) if isinstance(m, AIMessage) and text_of(m).strip()),
            "",
        )
        existing = await self.store.search(user_id, user_text, limit=8)
        ops = await self._extract(user_text, answer, existing)
        return await self._apply(user_id, thread_id, ops, {m.id for m in existing})

    async def _extract(self, user_text: str, answer: str, existing: list[Memory]) -> MemoryOps:
        prompt = PROMPT.format(
            existing="\n".join(f"{m.id}: {m.text}" for m in existing) or "(none)",
            exchange=f"USER: {user_text[:3000]}\nASSISTANT: {answer[:1500]}",
        )
        structured = self.model.with_structured_output(MemoryOps).with_config(NOSTREAM)
        result = await structured.ainvoke([HumanMessage(prompt)])
        return result if isinstance(result, MemoryOps) else MemoryOps.model_validate(result)

    async def _apply(
        self, user_id: str | None, thread_id: str | None, ops: MemoryOps, known: set[str]
    ) -> MemoryOps:
        applied = MemoryOps()
        for d in ops.delete:
            if d in known and await self.store.delete(user_id, d):  # only ids it was shown
                applied.delete.append(d)
        for u in ops.update:
            text = u.text.strip()[:MAX_LEN]
            current = await self.store.get(user_id, u.id) if u.id in known else None
            if current is None or current.text.strip().lower() == text.lower():
                continue  # unknown id, or a no-op "update"
            if _safe(text) and await self.store.update(user_id, u.id, text):
                applied.update.append(MemoryUpdate(id=u.id, text=text))
        for a in ops.add[:MAX_ADDS]:
            text = a.text.strip()[:MAX_LEN]
            if not _safe(text):
                continue
            dup = await self.store.search(user_id, text, limit=1)
            if dup and dup[0].text.strip().lower() == text.lower():
                continue
            await self.store.add(user_id, text, a.kind, thread_id)
            applied.add.append(NewMemory(text=text, kind=a.kind))
        if applied.add or applied.update or applied.delete:
            log.info(
                "memory_updated",
                added=len(applied.add),
                updated=len(applied.update),
                deleted=len(applied.delete),
            )
        return applied
