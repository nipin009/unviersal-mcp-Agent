"""Login throttling, security headers and production configuration checks."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from fastapi import Request, Response

from nexus.config import Settings


class LoginThrottle:
    """Failed-login limiter (in process memory, so per API process).

    Keyed by account (email) and by client address: a burst of wrong passwords for one account,
    or from one address across many accounts, is answered with 429 until the window passes.
    A successful login clears the account's failures.
    """

    def __init__(self, per_account: int = 8, per_client: int = 40, window_s: float = 900) -> None:
        self.per_account, self.per_client, self.window = per_account, per_client, window_s
        self._fails: dict[str, deque[float]] = {}

    def _recent(self, key: str, now: float) -> deque[float]:
        q = self._fails.setdefault(key, deque())
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def retry_after(self, email: str, client: str) -> int:
        """Seconds until another attempt is allowed (0 = allowed now)."""
        now = time.monotonic()
        waits = []
        for key, limit in (
            (f"a:{email.lower()}", self.per_account),
            (f"c:{client}", self.per_client),
        ):
            q = self._recent(key, now)
            if len(q) >= limit:
                waits.append(int(self.window - (now - q[0])) + 1)
        return max(waits, default=0)

    def failed(self, email: str, client: str) -> None:
        now = time.monotonic()
        for key in (f"a:{email.lower()}", f"c:{client}"):
            self._recent(key, now).append(now)
        if len(self._fails) > 10_000:  # bound memory under a spray of random emails
            for k in [k for k, q in self._fails.items() if not q][:5_000]:
                del self._fails[k]

    def succeeded(self, email: str) -> None:
        self._fails.pop(f"a:{email.lower()}", None)


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin-allow-popups",  # the OAuth popup posts back
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


async def security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


def production_problems(settings: Settings) -> list[str]:
    """Settings that are fine for local development but unsafe when deployed."""
    if settings.env != "prod":
        return []
    problems = []
    pw = settings.admin_password.get_secret_value() if settings.admin_password else ""
    if pw and len(pw) < 12:
        problems.append("NEXUS_ADMIN_PASSWORD must be at least 12 characters")
    if "*" in settings.cors_origins:
        problems.append("NEXUS_CORS_ORIGINS must list origins explicitly, not '*'")
    host = urlparse(settings.public_url).hostname or ""
    if not settings.public_url.startswith("https://") and host not in ("localhost", "127.0.0.1"):
        problems.append("NEXUS_PUBLIC_URL must use https:// unless it is localhost-only")
    if settings.otel_capture_content:
        problems.append(
            "NEXUS_OTEL_CAPTURE_CONTENT=true sends prompts and tool data to the trace backend; "
            "turn it off in production"
        )
    return problems
