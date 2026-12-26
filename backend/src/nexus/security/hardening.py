"""Login throttling, security headers and production configuration checks."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from cryptography.fernet import Fernet
from fastapi import Request, Response

from nexus.config import Settings


class LoginThrottle:
    """Failed-login limiter (in process memory, so per API process).

    Keyed by account and address together, by address, and by account: a burst of wrong
    passwords is answered with 429 until the window passes. The limit for an account from all
    addresses is much higher, so that a stranger who knows an email can't easily lock its owner
    out. A successful login clears that address's failures for the account.
    """

    def __init__(
        self,
        per_account: int = 8,
        per_client: int = 40,
        window_s: float = 900,
        per_account_anywhere: int = 100,
    ) -> None:
        self.per_account, self.per_client, self.window = per_account, per_client, window_s
        self.per_account_anywhere = per_account_anywhere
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
            (f"p:{email.lower()}|{client}", self.per_account),
            (f"a:{email.lower()}", self.per_account_anywhere),
            (f"c:{client}", self.per_client),
        ):
            q = self._recent(key, now)
            if len(q) >= limit:
                waits.append(int(self.window - (now - q[0])) + 1)
        return max(waits, default=0)

    def failed(self, email: str, client: str) -> None:
        now = time.monotonic()
        for key in (f"p:{email.lower()}|{client}", f"a:{email.lower()}", f"c:{client}"):
            self._recent(key, now).append(now)
        if len(self._fails) > 10_000:  # bound memory under a spray of random emails
            old = [k for k, q in self._fails.items() if not q or now - q[-1] > self.window]
            for k in old or list(self._fails)[:5_000]:
                del self._fails[k]

    def succeeded(self, email: str, client: str) -> None:
        self._fails.pop(f"p:{email.lower()}|{client}", None)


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
    if len(settings.jwt_secret.get_secret_value()) < 32:
        problems.append("NEXUS_JWT_SECRET must be a random text of 32 or more characters")
    try:
        Fernet(settings.secret_key.get_secret_value().encode())
    except ValueError:
        problems.append(
            "NEXUS_SECRET_KEY is missing or not a valid key; make one with: python -c "
            '"import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"'
        )
    if host in ("localhost", "127.0.0.1"):
        return problems
    # From here on: only when other people can reach it.
    if urlparse(settings.database_url).password in (None, "", "nexus"):
        problems.append("POSTGRES_PASSWORD must be your own, not the default")
    if settings.google_client_id and settings.google_allow_anyone:
        if not settings.admin_email:
            problems.append("NEXUS_ADMIN_EMAIL must name the admin's Google account")
        if settings.user_daily_messages <= 0:
            problems.append(
                "NEXUS_USER_DAILY_MESSAGES=0 lets any Google account ask without limit on your "
                "API key; set a number"
            )
    if settings.visitors and min(settings.user_daily_messages, settings.guests_daily_messages) <= 0:
        problems.append(
            "NEXUS_VISITORS=true lets anyone ask on your API key: set NEXUS_USER_DAILY_MESSAGES "
            "and NEXUS_GUESTS_DAILY_MESSAGES"
        )
    return problems
