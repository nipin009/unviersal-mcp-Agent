"""Planner (before acting) and reflection (before finishing) for multi-step requests.

Both are single LLM calls without tools and are kept out of the UI token stream. The planner
runs only for requests that look multi-step (heuristic, or always/never via settings); its plan
goes into the system prompt as guidance, not as a script. Reflection runs only when the turn used
tools, and can send the agent back to work once.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, HumanMessage
from pydantic import BaseModel, Field

from nexus.agent.context import NOSTREAM, render_transcript, text_of

PlannerMode = Literal["auto", "always", "off"]

_STEP_SPLIT = re.compile(
    r"\band then\b|\bthen\b|\bafter that\b|\bafterwards\b|\balso\b|\bfinally\b|;|\n|"
    r",\s*and\b|\band (?=(?:send|create|save|write|email|post|add|book|schedule|summari[sz]e|"
    r"compare|open|find|search|list|draft|update|delete|share)\b)",
    re.IGNORECASE,
)


def looks_multistep(request: str) -> bool:
    words = len(request.split())
    if words < 8:
        return False
    segments = [s for s in _STEP_SPLIT.split(request) if s and len(s.split()) >= 2]
    return len(segments) >= 2 or words >= 45


PLAN_PROMPT = """You are planning how an AI assistant will handle a user request using tools. \
Write a short numbered plan (2-5 steps). Each step is one concrete action, naming the tool to use \
when one fits. Include steps that use the result of earlier steps. Do not execute anything and do \
not answer the request. Output only the numbered list.

Available tools:
{tools}

Request:
{request}"""


async def make_plan(model: BaseChatModel, request: str, tools: Sequence[str]) -> str | None:
    prompt = PLAN_PROMPT.format(
        tools="\n".join(f"- {t}" for t in tools[:30]), request=request[:3000]
    )
    result = await model.with_config(NOSTREAM).ainvoke([HumanMessage(prompt)])
    lines = [ln.strip() for ln in text_of(result).splitlines() if re.match(r"^\s*\d+[.)]", ln)]
    return "\n".join(lines[:6]) or None


class Verdict(BaseModel):
    complete: bool = Field(description="true if the final answer fully addresses every part")
    missing: str = Field(default="", description="what is missing or wrong, if anything")


REFLECT_PROMPT = """Check an AI assistant's work. Does the final answer address every part of \
the user's request, based on the tool results shown (not on guesses)? Ignore style. If a part \
could not be done but the answer clearly says so and why, that counts as complete.

Conversation (latest turn):
{transcript}"""


async def reflect(model: BaseChatModel, turn: Sequence[AnyMessage]) -> Verdict:
    prompt = REFLECT_PROMPT.format(transcript=render_transcript(turn, tool_chars=800)[:12_000])
    structured = model.with_structured_output(Verdict).with_config(NOSTREAM)
    result = await structured.ainvoke([HumanMessage(prompt)])
    return result if isinstance(result, Verdict) else Verdict.model_validate(result)
