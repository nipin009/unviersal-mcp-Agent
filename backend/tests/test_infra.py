"""Integration checks for the docker compose stack."""

from __future__ import annotations

import os

import httpx
import pytest

pytestmark = pytest.mark.integration


def test_searxng_json_api() -> None:
    base = os.environ.get("SEARXNG_URL", "http://localhost:8888")
    r = httpx.get(
        f"{base}/search", params={"q": "model context protocol", "format": "json"}, timeout=20
    )
    assert r.status_code == 200, r.text[:200]
    assert "results" in r.json()
