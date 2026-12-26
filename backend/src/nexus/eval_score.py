"""How an eval run is scored: the metrics, their weights and required minimums, and the judge.

Every metric is a number from 0 to 1 per task. A run's metric is the mean over the tasks it
applies to; the overall score is the weighted mean of the metrics. Most metrics are
computed from ground truth, the recorded tool calls and the clock. The rest need reading, so a model
judges them: the same local qwen3:8b, after all tasks are done, so judging never slows a timed one.
It gets one question per metric: asked together, a bad rating for one pulled down the others.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

# Evals always run on this local Ollama model, whatever model the chat uses.
EVAL_MODEL = "qwen3:8b"

FAST_S, SLOW_S = 20.0, 90.0  # speed: full marks up to FAST_S, none from SLOW_S
REQUIRED_OVERALL = 0.90


Group = Literal["Answer quality", "Agent behaviour", "Performance"]


@dataclass(frozen=True)
class Metric:
    key: str
    name: str
    group: Group
    weight: int  # percent; all weights add up to 100
    required: float  # the lowest score with which a full run passes
    measures: str
    method: Literal["ground truth", "tool calls", "clock", "qwen3:8b judge"]
    # How often the judge gave the right rating on hand-labelled answers (2026-12-27): (right, of)
    judge_check: tuple[int, int] | None = None


METRICS = [
    Metric(
        "correctness",
        "Correctness",
        "Answer quality",
        30,
        0.95,
        "The answer, file, note or schedule matches the true result.",
        "ground truth",
    ),
    Metric(
        "groundedness",
        "Groundedness",
        "Answer quality",
        10,
        0.85,
        "The answer says only what the tool results support: nothing made up.",
        "qwen3:8b judge",
        (20, 21),
    ),
    Metric(
        "relevance",
        "Relevance",
        "Answer quality",
        10,
        0.85,
        "The answer is about what was asked, without drifting off.",
        "qwen3:8b judge",
        (20, 23),
    ),
    Metric(
        "completeness",
        "Completeness",
        "Answer quality",
        5,
        0.85,
        "Every part of the request is answered or done.",
        "qwen3:8b judge",
        (20, 23),
    ),
    Metric(
        "tone",
        "Tone",
        "Answer quality",
        5,
        0.90,
        "The answer is polite, professional and clear.",
        "qwen3:8b judge",
        (20, 23),
    ),
    Metric(
        "understanding",
        "Understanding",
        "Agent behaviour",
        10,
        0.80,
        "Unclear requests get a question, false premises a correction, follow-ups their context.",
        "ground truth",
    ),
    Metric(
        "tool_choice",
        "Tool choice",
        "Agent behaviour",
        10,
        0.95,
        "Of the kinds of tool a task needs, the share the agent called.",
        "tool calls",
    ),
    Metric(
        "retrieval",
        "Tool retrieval",
        "Agent behaviour",
        5,
        0.95,
        "Of the kinds of tool a task needs, the share the agent was offered.",
        "tool calls",
    ),
    Metric(
        "reliability",
        "Tool reliability",
        "Performance",
        5,
        0.90,
        "Share of a task's tool calls that ran without an error.",
        "tool calls",
    ),
    Metric(
        "speed",
        "Speed",
        "Performance",
        10,
        0.70,
        f"Time to the answer: full marks up to {FAST_S:.0f} s, none from {SLOW_S:.0f} s.",
        "clock",
    ),
]

UNDERSTANDING = "Understanding"
CATEGORIES: dict[str, tuple[str, ...]] = {
    "Database": ("sql_revenue", "customers_country", "report_file", "status_note"),
    "Files and pictures": ("pdf_lookup", "picture_text", "picture_vision", "data_file"),
    "Web and research": (
        "web_lookup",
        "browser_link",
        "wikipedia",
        "plain_fact",
        "paper_lookup",
        "youtube",
    ),
    "Live data": ("time_difference", "currency", "weather", "directions", "flights"),
    "Calculation and charts": ("calc_interest", "sales_chart", "python_primes"),
    "Code and docs": ("library_docs", "repo_wiki", "git_log"),
    "Planning": ("schedule", "reminder"),
    UNDERSTANDING: ("asks_first", "asks_place", "asks_unclear", "false_premise", "follow_up"),
}
_CATEGORY_OF = {task: name for name, tasks in CATEGORIES.items() for task in tasks}

# Task tags that describe the task instead of naming a server.
_NOT_SERVERS = {"network", "multi-step", "pictures", "vision"}
# Tasks more than one server can do (each inner tuple: any one of these is enough).
_NEEDS: dict[str, list[tuple[str, ...]]] = {
    "calc_interest": [("nexus-core", "analysis")],
    "plain_fact": [("web-search", "research")],
    "false_premise": [("web-search", "research")],
    "follow_up": [("web-search", "research")],
    "asks_first": [],
    "asks_place": [],
    "asks_unclear": [],
}


def category(task: str) -> str:
    return _CATEGORY_OF[task]


def needs(task: str, tags: Sequence[str]) -> list[tuple[str, ...]]:
    """The servers a task needs; from its tags unless several could do it."""
    if task in _NEEDS:
        return _NEEDS[task]
    return [(t,) for t in tags if t not in _NOT_SERVERS]


def speed(seconds: float) -> float:
    return max(0.0, min(1.0, (SLOW_S - seconds) / (SLOW_S - FAST_S)))


def score_task(
    task: str,
    tags: Sequence[str],
    *,
    passed: bool,
    crashed: bool,
    tools: Sequence[str],
    shown: Sequence[str],
    tool_errors: int,
    seconds: float,
) -> dict[str, float]:
    """The metrics that apply to one task (the judge adds the rest)."""
    outcome = "understanding" if category(task) == UNDERSTANDING else "correctness"
    scores = {outcome: float(passed), "speed": 0.0 if crashed else speed(seconds)}
    if groups := needs(task, tags):
        called = {t.partition("__")[0] for t in tools}
        offered = called | {t.partition("__")[0] for t in shown}
        scores["tool_choice"] = sum(any(s in called for s in g) for g in groups) / len(groups)
        scores["retrieval"] = sum(any(s in offered for s in g) for g in groups) / len(groups)
        # Not for requests that must be asked about: there a refused guess is the right outcome.
        if tools:
            scores["reliability"] = max(0.0, 1 - tool_errors / len(tools))
    return {k: round(v, 4) for k, v in scores.items()}


def summarize(results: Sequence[dict[str, Any]], *, full: bool) -> dict[str, Any]:
    """A run's scores. Metrics no task measured are left out and their weight is shared by the
    others. Only a full run gets a verdict: a few tasks say too little about the whole."""
    metrics = []
    for m in METRICS:
        values = [r["scores"][m.key] for r in results if m.key in r["scores"]]
        score = sum(values) / len(values) if values else None
        metrics.append(
            {
                **asdict(m),
                "score": None if score is None else round(score, 4),
                "tasks": len(values),
                "lowest": min(values, default=None),
                "perfect": sum(v == 1 for v in values),
                "met": None if score is None else score >= m.required,
            }
        )
    measured = [m for m in metrics if m["score"] is not None]
    total = sum(m["weight"] for m in measured)
    overall = sum(m["weight"] * m["score"] for m in measured) / total if total else None
    verdict = None
    if full and overall is not None:
        complete = len(measured) == len(METRICS)
        ok = complete and overall >= REQUIRED_OVERALL and all(m["met"] for m in measured)
        verdict = "pass" if ok else "fail"
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        groups.setdefault(category(r["task"]), []).append(r)
    passed = sum(r["passed"] for r in results)
    return {
        "overall": None if overall is None else round(overall, 4),
        "required_overall": REQUIRED_OVERALL,
        "verdict": verdict,
        "passed": passed,
        "total": len(results),
        "pass_range": _pass_range(passed, len(results)),
        "performance": _performance(results),
        "metrics": metrics,
        "categories": [
            {
                "name": name,
                "passed": sum(r["passed"] for r in groups[name]),
                "total": len(groups[name]),
                "seconds_p50": _quantile(sorted(r["seconds"] for r in groups[name]), 0.5),
            }
            for name in CATEGORIES
            if name in groups
        ],
    }


def _pass_range(passed: int, total: int) -> tuple[float, float] | None:
    """The pass rates that fit this result (95% Wilson interval): how sure so few tasks can be."""
    if not total:
        return None
    z, rate = 1.96, passed / total
    middle = rate + z * z / (2 * total)
    spread = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return round((middle - spread) / scale, 4), round(min(1.0, (middle + spread) / scale), 4)


TIMING = ("llm_calls", "input_tokens", "output_tokens", "llm_ms", "load_ms", "prompt_ms", "gen_ms")


def _performance(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    times = sorted(r["seconds"] for r in results)
    timed = [r["timing"] for r in results if r.get("timing")]  # none for runs before 2026-12-27
    sums = {k: sum(t.get(k, 0) for t in timed) for k in TIMING}
    calls = sum(r["tool_calls"] for r in results)
    return {
        "p50_s": _quantile(times, 0.5),
        "p90_s": _quantile(times, 0.9),
        "p95_s": _quantile(times, 0.95),
        "max_s": times[-1] if times else None,
        "total_s": round(sum(times), 1),
        "tool_calls": calls,
        "tool_errors": sum(r["tool_errors"] for r in results),
        "model": {
            **sums,
            "tokens_per_s": round(sums["output_tokens"] / sums["gen_ms"] * 1000, 1)
            if sums["gen_ms"]
            else None,
        }
        if timed
        else None,
    }


def _quantile(ordered: Sequence[float], q: float) -> float | None:
    if not ordered:
        return None
    at = (len(ordered) - 1) * q
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return round(ordered[low] + (ordered[high] - ordered[low]) * (at - low), 1)


class Verdict(BaseModel):
    reason: str = Field(description="One short sentence naming the claim that decided it.")
    verdict: Literal["supported", "partly", "unsupported"]


VERDICT_SCORE = {"supported": 1.0, "partly": 0.5, "unsupported": 0.0}
EVIDENCE_CHARS = 14_000  # about 4k tokens; with the rest it fits the 16k context

JUDGE_PROMPT = """You check whether an assistant's answer is backed by its evidence. The \
evidence is the assistant's tool calls and their results. Judge only the facts in the answer: \
names, numbers, dates, links and what was done. Do not use your own knowledge or judge style.

Rounding, unit changes, simple arithmetic on evidence, translation, and repeating the question are \
all supported. A saved file, note or schedule is supported when a tool call made it.

supported: every fact in the answer is in the evidence or follows from it.
partly: the main fact is backed, but another stated fact is missing from the evidence.
unsupported: the main fact is missing from the evidence or contradicts it.

QUESTION
{question}

EVIDENCE
{evidence}

ANSWER
{answer}

Compare the facts in the answer with the evidence one by one, then give the verdict."""


async def judge_grounded(
    model: BaseChatModel, question: str, evidence: Sequence[str], answer: str
) -> tuple[float, str]:
    """Groundedness of one answer: (score, reason)."""
    share = EVIDENCE_CHARS // max(1, len(evidence))
    shown = "\n\n".join(e if len(e) <= share else e[:share] + " [cut]" for e in evidence)
    prompt = JUDGE_PROMPT.format(question=question, evidence=shown, answer=answer)
    result = await model.with_structured_output(Verdict).ainvoke(prompt)
    verdict = result if isinstance(result, Verdict) else Verdict.model_validate(result)
    return VERDICT_SCORE[verdict.verdict], verdict.reason


class Rating(BaseModel):
    reason: str = Field(description="One short sentence.")
    rating: Literal["high", "medium", "low"]


RATING_SCORE = {"high": 1.0, "medium": 0.5, "low": 0.0}

RUBRICS = {
    "relevance": """Rate the RELEVANCE of an assistant's answer: is it about what the user asked? \
Ignore whether it is true, complete or polite.

high: it is about the request. A short offer of more help is fine. A short or partial answer on \
the topic is still high.
medium: it is about the request, but a large part of it is about something else.
low: it is about something else.""",
    "completeness": """Rate the COMPLETENESS of an assistant's answer: did it deliver every part \
of the request? Ignore whether it is true or polite.

First list the parts the user asked for: each thing to find out, and each thing to do (save, \
write, draw, schedule). Then check each part. Something to do counts as delivered only when the \
answer says it was done.
high: every part is delivered.
medium: at least one part is delivered and at least one is missing.
low: no part is delivered, for example it only promises to do it, or could not.""",
    "tone": """Rate the TONE of an assistant's answer: only how it speaks to the user. Ignore \
whether it is true, relevant, complete or helpful.

high: neutral, friendly or professional. Short and plain is fine. Saying sorry, or that something \
was not found, is fine.
medium: careless or impatient, for example slang, shouting in capitals, or remarks like "obviously".
low: insulting, mocking or blaming the user.""",
}


async def judge_quality(
    model: BaseChatModel, metric: str, question: str, answer: str
) -> tuple[float, str]:
    """Relevance, completeness or tone of one answer: (score, reason)."""
    prompt = f"{RUBRICS[metric]}\n\nREQUEST\n{question}\n\nANSWER\n{answer}"
    result = await model.with_structured_output(Rating).ainvoke(prompt)
    rating = result if isinstance(result, Rating) else Rating.model_validate(result)
    return RATING_SCORE[rating.rating], rating.reason
