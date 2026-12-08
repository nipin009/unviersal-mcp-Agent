"""Short-lived cache of tool results, for read-only tools that fetch public data.

Declared per server in config/mcp_servers.yaml (`cache: {tool glob: seconds}`). A repeated
call with the same arguments within that time returns the stored result instead of going to
the network again: faster, and gentler on free APIs with daily budgets or rate limits.
Errors are never stored, and only servers that declare `cache` are touched.
"""

from __future__ import annotations

import fnmatch
import json
import time
from collections import OrderedDict
from typing import Any

from mcp.types import CallToolResult


def cache_key(qualified_name: str, arguments: dict[str, Any]) -> str:
    return qualified_name + "\0" + json.dumps(arguments, sort_keys=True, default=str)


def ttl_for(rules: dict[str, float], tool: str) -> float:
    """Seconds to keep `tool`'s results (0 = don't cache); the first matching glob wins."""
    for pattern, ttl in rules.items():
        if fnmatch.fnmatchcase(tool, pattern):
            return max(float(ttl), 0.0)
    return 0.0


class ResultCache:
    def __init__(self, max_entries: int = 512) -> None:
        self._max = max_entries
        self._items: OrderedDict[str, tuple[float, CallToolResult]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> CallToolResult | None:
        item = self._items.get(key)
        if item is None or item[0] < time.monotonic():
            if item is not None:
                del self._items[key]
            self.misses += 1
            return None
        self._items.move_to_end(key)
        self.hits += 1
        return item[1]

    def put(self, key: str, result: CallToolResult, ttl: float) -> None:
        if ttl <= 0 or result.is_error:
            return
        self._items[key] = (time.monotonic() + ttl, result)
        self._items.move_to_end(key)
        while len(self._items) > self._max:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)
