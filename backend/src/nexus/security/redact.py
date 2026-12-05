"""Redaction of secrets and oversized values before logging/auditing tool arguments."""

from __future__ import annotations

import re
from typing import Any

_SECRET_KEY = re.compile(
    r"pass(word)?|secret|token|api[_-]?key|authorization|cookie|credential|private[_-]?key",
    re.IGNORECASE,
)
_SECRET_VALUE = re.compile(
    r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|"
    r"xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)
MAX_STR = 500


def redact(value: Any, *, max_str: int = MAX_STR, _depth: int = 0) -> Any:
    if _depth > 8:
        return "…"
    if isinstance(value, dict):
        return {
            k: "***"
            if _SECRET_KEY.search(str(k))
            else redact(v, max_str=max_str, _depth=_depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v, max_str=max_str, _depth=_depth + 1) for v in value[:100]]
    if isinstance(value, str):
        value = _SECRET_VALUE.sub("***", value)
        return value if len(value) <= max_str else value[:max_str] + f"…[{len(value)} chars]"
    return value
