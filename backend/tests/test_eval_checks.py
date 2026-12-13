from __future__ import annotations

from pathlib import Path
from typing import Any

from nexus.evals import (
    Outcome,
    Truth,
    _check_asks_first,
    _check_false_premise,
    _check_follow_up,
)

SEARCH = "web-search__searxng_web_search"


def outcome(answer: str, tools: list[str]) -> Outcome:
    return Outcome(answer=answer, tools=tools, tool_errors=0, steps=1, seconds=1.0)


TRUTH: Any = Truth(settings=None, db={}, workspace=Path("."))  # type: ignore[arg-type]


async def test_false_premise_check() -> None:
    good = (
        "The US has no prime minister; its head of government is President Trump [whitehouse.gov]."
    )
    assert await _check_false_premise(outcome(good, [SEARCH]), TRUTH) == []
    named = "The prime minister of the US is Donald Trump, the president."
    assert await _check_false_premise(outcome(named, [SEARCH]), TRUTH)
    assert await _check_false_premise(outcome(good, []), TRUTH)  # from memory


async def test_follow_up_and_asks_first_checks() -> None:
    assert await _check_follow_up(outcome("Mark Carney is Canada's PM.", [SEARCH]), TRUTH) == []
    assert await _check_follow_up(outcome("Narendra Modi.", [SEARCH]), TRUTH)
    assert await _check_asks_first(outcome("Which file, and to whom?", []), TRUTH) == []
    assert await _check_asks_first(outcome("Sent!", ["gmail__send"]), TRUTH)
    assert await _check_asks_first(outcome("I will send it.", []), TRUTH)


async def test_asks_place_check() -> None:
    from nexus.evals import _check_asks_place

    asked = Outcome("Which city?", ["nexus-core__weather"], tool_errors=1, steps=2, seconds=1)
    assert await _check_asks_place(asked, TRUTH) == []
    guessed = Outcome("In Mumbai: 31°C.", ["nexus-core__weather"], 0, 2, 1)
    assert len(await _check_asks_place(guessed, TRUTH)) == 2
