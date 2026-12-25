from __future__ import annotations

import psycopg
import pytest
from nexus.config import Settings, get_settings
from pydantic import SecretStr


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


ADMIN = ("admin@test.local", "correct horse battery staple")


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    base = get_settings()
    admin_dsn = base.database_url
    test_dsn = admin_dsn.rsplit("/", 1)[0] + "/nexus_test"
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS nexus_test WITH (FORCE)")
        conn.execute("CREATE DATABASE nexus_test")
    return base.model_copy(
        update={
            "database_url": test_dsn,
            "google_client_id": None,  # whatever the developer's .env turns on
            "google_client_secret": None,
            "admin_email": ADMIN[0],
            "admin_password": SecretStr(ADMIN[1]),
            "memory_enabled": False,  # the test factory supplies an in-memory store
            "agent_understand": False,  # nor to the "what did they mean" step
            "llm_warmup": False,  # scripted test models must not lose a reply to it
            "jwt_secret": SecretStr("x" * 48),
        }
    )
