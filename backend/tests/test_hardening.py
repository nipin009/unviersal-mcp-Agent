from __future__ import annotations

from typing import Any

from cryptography.fernet import Fernet
from nexus.agent.runs import public_error
from nexus.config import Settings
from nexus.security.hardening import LoginThrottle, production_problems
from pydantic import SecretStr


def test_throttle_per_account_and_reset_on_success() -> None:
    t = LoginThrottle(per_account=3, per_client=100, window_s=60)
    for _ in range(3):
        assert t.retry_after("A@x.io", "1.1.1.1") == 0
        t.failed("A@x.io", "1.1.1.1")
    assert 0 < t.retry_after("a@x.io", "1.1.1.1") <= 61  # same account, case-insensitive
    assert t.retry_after("a@x.io", "2.2.2.2") == 0  # the owner, elsewhere, is not locked out
    assert t.retry_after("b@x.io", "1.1.1.1") == 0  # other accounts unaffected
    t.succeeded("a@x.io", "1.1.1.1")
    assert t.retry_after("a@x.io", "1.1.1.1") == 0


def test_throttle_per_client_across_accounts() -> None:
    t = LoginThrottle(per_account=100, per_client=5, window_s=60)
    for i in range(5):
        t.failed(f"user{i}@x.io", "9.9.9.9")
    assert t.retry_after("someone@x.io", "9.9.9.9") > 0
    assert t.retry_after("someone@x.io", "8.8.8.8") == 0


def test_many_addresses_guessing_one_account_are_stopped() -> None:
    t = LoginThrottle(per_account=3, per_client=100, window_s=60, per_account_anywhere=5)
    for i in range(5):
        t.failed("a@x.io", f"10.0.0.{i}")
    assert t.retry_after("a@x.io", "7.7.7.7") > 0


SAFE: dict[str, Any] = {
    "env": "prod",
    "public_url": "https://hugo.example.com",
    "cors_origins": ["https://hugo.example.com"],
    "admin_password": SecretStr("a long enough password"),
    "admin_email": "me@example.com",
    "jwt_secret": SecretStr("j" * 48),
    "secret_key": SecretStr(Fernet.generate_key().decode()),
    "database_url": "postgresql://nexus:a-real-password@postgres:5432/nexus",
    "google_client_id": None,
    "google_allow_anyone": False,
    "visitors": False,
    "otel_capture_content": False,
}


def problems(**changes: Any) -> list[str]:
    return production_problems(Settings(**{**SAFE, **changes}))


def test_production_checks() -> None:
    assert production_problems(Settings(env="dev", public_url="http://localhost:8000")) == []
    assert problems() == []
    bad = problems(
        public_url="http://example.com",
        cors_origins=["*"],
        admin_password=SecretStr("short"),
        otel_capture_content=True,
    )
    assert len(bad) == 4
    default_db = "postgresql://nexus:nexus@postgres:5432/nexus"
    for changes, name in (
        ({"jwt_secret": SecretStr("short")}, "NEXUS_JWT_SECRET"),
        ({"secret_key": SecretStr("not a key")}, "NEXUS_SECRET_KEY"),
        ({"database_url": default_db}, "POSTGRES_PASSWORD"),
    ):
        [problem] = problems(**changes)
        assert name in problem
    # A localhost-only deployment needs no TLS and may keep the default database password.
    assert problems(public_url="http://localhost:8080", database_url=default_db) == []


def test_production_wants_a_daily_limit_when_anyone_may_sign_in() -> None:
    open_door: dict[str, Any] = {
        "google_client_id": "cid",
        "google_client_secret": SecretStr("csecret"),
        "google_allow_anyone": True,
    }
    assert problems(**open_door) == []  # 10 a day by default
    [problem] = problems(**open_door, user_daily_messages=0)
    assert "NEXUS_USER_DAILY_MESSAGES" in problem
    [problem] = problems(**open_door, admin_email="")
    assert "NEXUS_ADMIN_EMAIL" in problem


def test_production_wants_daily_limits_for_visitors() -> None:
    limits = {"user_daily_messages": 10, "guests_daily_messages": 200}
    assert problems(visitors=True, **limits) == []
    for name in limits:
        [problem] = problems(visitors=True, **{**limits, name: 0})
        assert "NEXUS_VISITORS" in problem


def test_only_admins_see_error_details() -> None:
    detail = "ConnectError: postgres:5432 refused"
    assert public_error(detail, admin=True) == detail
    assert "postgres" not in public_error(detail, admin=False)
    quota = "429 RESOURCE_EXHAUSTED project 12345"
    assert "wait a minute" in public_error(quota, admin=False)
