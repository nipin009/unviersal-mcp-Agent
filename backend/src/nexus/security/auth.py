"""Password hashing, JWT issuing/verification and the FastAPI auth dependency."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash

from nexus.config import Settings
from nexus.db.pool import Pool

_hasher = PasswordHash.recommended()  # argon2id
_bearer = HTTPBearer(auto_error=False)
ALGORITHM = "HS256"


@dataclass(frozen=True)
class User:
    id: uuid.UUID
    email: str
    display_name: str
    is_admin: bool


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:  # Google-only account: no password sign-in
        return False
    try:
        return _hasher.verify(password, password_hash)
    except Exception:
        return False


def _secret(settings: Settings) -> str:
    secret = settings.jwt_secret.get_secret_value()
    if len(secret) < 32:
        raise RuntimeError("NEXUS_JWT_SECRET must be set (at least 32 characters)")
    return secret


VISITOR_DOMAIN = "@visitor.invalid"  # .invalid never exists, so nobody can own the address
VISITOR_TTL_S = 30 * 24 * 3600  # a visitor can't sign in again: the token is the account


def issue_token(settings: Settings, user: User) -> tuple[str, int]:
    visitor = user.email.endswith(VISITOR_DOMAIN)
    ttl = VISITOR_TTL_S if visitor else settings.jwt_ttl_minutes * 60
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "iat": now,
        "exp": now + timedelta(seconds=ttl),
        "iss": "nexus",
    }
    return jwt.encode(payload, _secret(settings), algorithm=ALGORITHM), ttl


def decode_token(settings: Settings, token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        _secret(settings),
        algorithms=[ALGORITHM],
        issuer="nexus",
        options={"require": ["exp", "sub"]},
    )


def _row_to_user(row: dict[str, Any]) -> User:
    return User(row["id"], row["email"], row["display_name"], row["is_admin"])


async def get_user_by_email(pool: Pool, email: str) -> tuple[User, str | None] | None:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, email, display_name, is_admin, password_hash FROM users "
            "WHERE lower(email) = lower(%s) AND is_active",
            (email,),
        )
        row = await cur.fetchone()
    return (_row_to_user(row), row["password_hash"]) if row else None


async def create_user(
    pool: Pool, email: str, password: str, *, display_name: str = "", is_admin: bool = False
) -> User:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO users (email, password_hash, display_name, is_admin) "
            "VALUES (%s, %s, %s, %s) RETURNING id, email, display_name, is_admin",
            (email, hash_password(password), display_name, is_admin),
        )
        row = await cur.fetchone()
    assert row is not None
    return _row_to_user(row)


async def create_visitor(pool: Pool) -> User:
    """A new non-admin user for someone who doesn't sign in; no password, so only the token
    given to their browser opens it."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO users (email, password_hash, display_name) VALUES (%s, NULL, 'Visitor') "
            "RETURNING id, email, display_name, is_admin",
            (f"visitor-{uuid.uuid4().hex[:12]}{VISITOR_DOMAIN}",),
        )
        row = await cur.fetchone()
    assert row is not None
    return _row_to_user(row)


async def google_user(
    pool: Pool, sub: str, email: str, name: str, admin_email: str | None
) -> User | None:
    """The user for a Google account: found by its Google id, else linked to the user with
    the same (Google-verified) email, else created. None if that user is deactivated or the
    email already belongs to another Google account."""
    select = "SELECT id, email, display_name, is_admin, is_active, google_sub FROM users "
    async with pool.connection() as conn:
        cur = await conn.execute(select + "WHERE google_sub = %s", (sub,))
        row = await cur.fetchone()
        if row is None:
            cur = await conn.execute(select + "WHERE lower(email) = lower(%s)", (email,))
            row = await cur.fetchone()
            if row is not None and row["google_sub"] is None:
                await conn.execute(
                    "UPDATE users SET google_sub = %s WHERE id = %s", (sub, row["id"])
                )
            elif row is not None:
                return None  # the email moved to another Google account
        if row is None:
            is_admin = bool(admin_email) and email.lower() == (admin_email or "").lower()
            cur = await conn.execute(
                "INSERT INTO users (email, password_hash, display_name, is_admin, google_sub) "
                "VALUES (%s, NULL, %s, %s, %s) "
                "RETURNING id, email, display_name, is_admin, is_active",
                (email, name or email.split("@")[0], is_admin, sub),
            )
            row = await cur.fetchone()
    assert row is not None
    return _row_to_user(row) if row["is_active"] else None


async def avatar_of(pool: Pool, user_id: uuid.UUID) -> str | None:
    """The profile photo; apart from `User`, which every request loads."""
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT avatar FROM users WHERE id = %s", (user_id,))
        row = await cur.fetchone()
    return row["avatar"] if row else None


async def update_profile(pool: Pool, user_id: uuid.UUID, changes: dict[str, str | None]) -> User:
    """Change the user's own `display_name` and/or `avatar` (None removes the photo)."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "UPDATE users SET display_name = COALESCE(%(display_name)s, display_name), "
            "avatar = CASE WHEN %(set_avatar)s THEN %(avatar)s ELSE avatar END "
            "WHERE id = %(id)s RETURNING id, email, display_name, is_admin",
            {
                "id": user_id,
                "display_name": changes.get("display_name"),
                "avatar": changes.get("avatar"),
                "set_avatar": "avatar" in changes,
            },
        )
        row = await cur.fetchone()
    assert row is not None
    return _row_to_user(row)


async def ensure_admin(pool: Pool, settings: Settings) -> None:
    if not settings.admin_email or not settings.admin_password:
        return
    if await get_user_by_email(pool, settings.admin_email) is None:
        await create_user(
            pool,
            settings.admin_email,
            settings.admin_password.get_secret_value(),
            display_name="Admin",
            is_admin=True,
        )


async def current_user(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "not authenticated", headers={"WWW-Authenticate": "Bearer"}
    )
    # Only the header: an address with a token in it ends up in logs and browser history.
    token = creds.credentials if creds else None
    if not token:
        raise unauthorized
    try:
        claims = decode_token(request.app.state.settings, token)
        user_id = uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise unauthorized from exc
    async with request.app.state.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, email, display_name, is_admin FROM users WHERE id = %s AND is_active",
            (user_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise unauthorized
    user = _row_to_user(row)
    if (rt := getattr(request.app.state, "runtime", None)) is not None:
        rt.hub.note_user(str(user.id), user.is_admin)
    return user


async def admin_ids(pool: Pool) -> list[str]:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT id FROM users WHERE is_admin AND is_active")
        return [str(r["id"]) for r in await cur.fetchall()]


async def admin_user(user: Annotated[User, Depends(current_user)]) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "admin only")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
AdminUser = Annotated[User, Depends(admin_user)]
