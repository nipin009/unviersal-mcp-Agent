"""Requests to see something: pictures or a diagram.

The chat shows the pictures an image search finds and draws Mermaid code, but the model can't
know that: asked for "some dogs images" it replied with a list of links. A note says so, added
after the user's message only for such requests, so every other prompt stays as it was."""

from __future__ import annotations

import re

_PICTURES = re.compile(
    r"\b(?:images|pictures|photos|pics|photographs|wallpapers|posters|logos)\b"
    r"|\b(?:image|picture|photo|pic|photograph|poster|logo)\s+(?:of|for)\b",
    re.IGNORECASE,
)
# The user's own pictures, container images, and pictures to make or change rather than find.
_NOT_A_SEARCH = re.compile(
    r"\b(?:my|our|this|these|those|upload(?:ed|s)?|attach(?:ed|ment|ments)?|docker|container"
    r"|kubernetes|registry|disk|iso|folders?|downloads|desktop|laptop|drive|gmail|e-?mails?"
    r"|notion|github|repo|workspace|generate|create|design|edit|resize|crop|compress|convert)\b",
    re.IGNORECASE,
)
_DIAGRAM = re.compile(
    r"\b(?:diagrams?|flow\s?charts?|mind\s?maps?|org(?:ani[sz]ation(?:al)?)?\s?charts?"
    r"|gantt(?:\s+charts?)?|mermaid)\b",
    re.IGNORECASE,
)


def wants_pictures(request: str) -> bool:
    return bool(_PICTURES.search(request)) and not _NOT_A_SEARCH.search(request)


def wants_diagram(request: str) -> bool:
    return bool(_DIAGRAM.search(request)) and not re.search(
        r"\b(?:upload(?:ed|s)?|attach(?:ed|ment|ments)?)\b", request, re.IGNORECASE
    )


def visuals_note(request: str) -> str | None:
    parts = []
    if wants_pictures(request):
        parts.append(
            "# Pictures\nThe chat shows the pictures an image search finds, right under your "
            'answer. Call the web search tool with categories set to "images", then reply in '
            "plain sentences with no links, picture addresses or emoji: the pictures are already "
            "there."
        )
    if wants_diagram(request):
        parts.append(
            "# Diagrams\nThe chat draws Mermaid code. For a process, structure, plan or "
            "relationship, answer with one ```mermaid code block (flowchart, sequenceDiagram, "
            'mindmap, ...) with every label in double quotes, e.g. A["Order placed"] --> '
            'B["Paid?"], then explain it in a sentence or two. Don\'t save it to a file unless '
            "asked."
        )
    return "\n\n".join(parts) or None
