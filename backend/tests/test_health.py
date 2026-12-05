from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from nexus.api.app import create_app
from nexus.config import Settings


def test_live() -> None:
    with TestClient(create_app()) as client:
        r = client.get("/health/live")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_ready_reports_degraded_when_db_unreachable() -> None:
    bad = Settings(database_url="postgresql://nexus:nexus@127.0.0.1:1/nexus")
    with TestClient(create_app(bad)) as client:
        r = client.get("/health/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["database"]["ok"] is False


@pytest.mark.integration
def test_ready_with_real_database(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        r = client.get("/health/ready")
    assert r.status_code == 200, r.text
    assert r.json()["checks"]["database"]["pgvector"] is True
