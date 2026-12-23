"""Requests for pictures and diagrams (agent/visuals.py)."""

import pytest
from nexus.agent.visuals import visuals_note, wants_diagram, wants_pictures
from nexus.evals import TASKS


@pytest.mark.parametrize(
    "request_",
    [
        "gvie some dogs images",
        "show me pictures of the Taj Mahal",
        "a photo of a red panda",
        "marvel posters",
        "show me\nShow me the posters of Avengers: Doomsday",  # request and its meaning
        "explain photosynthesis with images",
    ],
)
def test_wants_pictures(request_: str) -> None:
    assert wants_pictures(request_)
    assert 'categories set to "images"' in (visuals_note(request_) or "")


@pytest.mark.parametrize(
    "request_",
    [
        "list my docker images",
        "find the photos in my downloads folder",
        "what is in this picture?",
        "how many people are in the uploaded pictures?",
        "show my meetings for today",
        "generate images of a cat",
        "design a poster for my shop",
    ],
)
def test_other_requests_get_no_picture_note(request_: str) -> None:
    assert not wants_pictures(request_)


def test_wants_diagram() -> None:
    assert wants_diagram("draw a flowchart of how a bill becomes law")
    assert wants_diagram("architecture diagram of a web app")
    assert not wants_diagram("what does the diagram in the attached PDF show?")
    assert not wants_diagram("make a bar chart of sales")
    assert "```mermaid" in (visuals_note("sequence diagram of a login") or "")


def test_eval_prompts_are_unchanged() -> None:
    """The note is only for requests to see something: no eval task's prompt gets one."""
    assert [t.name for t in TASKS if visuals_note(t.request)] == []
