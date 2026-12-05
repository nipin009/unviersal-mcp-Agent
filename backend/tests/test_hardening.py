from __future__ import annotations

from nexus.config import Settings
from nexus.security.hardening import LoginThrottle, production_problems
from pydantic import SecretStr


def test_throttle_per_account_and_reset_on_success() -> None:
    t = LoginThrottle(per_account=3, per_client=100, window_s=60)
    for _ in range(3):
        assert t.retry_after("A@x.io", "1.1.1.1") == 0
        t.failed("A@x.io", "1.1.1.1")
    assert 0 < t.retry_after("a@x.io", "2.2.2.2") <= 61  # same account, case-insensitive
    assert t.retry_after("b@x.io", "1.1.1.1") == 0  # other accounts unaffected
    t.succeeded("a@x.io")
    assert t.retry_after("a@x.io", "1.1.1.1") == 0


def test_throttle_per_client_across_accounts() -> None:
    t = LoginThrottle(per_account=100, per_client=5, window_s=60)
    for i in range(5):
        t.failed(f"user{i}@x.io", "9.9.9.9")
    assert t.retry_after("someone@x.io", "9.9.9.9") > 0
    assert t.retry_after("someone@x.io", "8.8.8.8") == 0


def test_production_checks() -> None:
    dev = Settings(env="dev", public_url="http://localhost:8000")
    assert production_problems(dev) == []
    bad = Settings(
        env="prod",
        public_url="http://example.com",
        cors_origins=["*"],
        admin_password=SecretStr("short"),
        otel_capture_content=True,
    )
    assert len(production_problems(bad)) == 4
    ok = Settings(
        env="prod",
        public_url="https://nexus.example.com",
        cors_origins=["https://nexus.example.com"],
        admin_password=SecretStr("a long enough password"),
    )
    assert production_problems(ok) == []
    local = ok.model_copy(update={"public_url": "http://localhost:8080"})
    assert production_problems(local) == []  # a localhost-only deployment needs no TLS
