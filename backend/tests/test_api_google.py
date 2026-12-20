"""Sign in with Google and the demo limits through the API (real Postgres; Google faked)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from conftest import ADMIN
from langchain_core.messages import AIMessage
from nexus.config import Settings
from nexus.documents.library import DocumentLibrary
from nexus.security import google
from pydantic import SecretStr
from test_api import login, running_app

pytestmark = pytest.mark.integration


def google_settings(base: Settings, **extra: Any) -> Settings:
    return base.model_copy(
        update={
            "google_client_id": "cid.apps.googleusercontent.com",
            "google_client_secret": SecretStr("csecret"),
            "app_url": "http://app.test",
            **extra,
        }
    )


def fake_google(monkeypatch: pytest.MonkeyPatch, sub: str, email: str) -> list[dict[str, Any]]:
    """Google's token endpoint answers with this account; returns the calls it got."""
    calls: list[dict[str, Any]] = []

    async def exchange(
        client_id: str, secret: str, redirect: str, code: str, flow: dict[str, str]
    ) -> google.GoogleIdentity:
        calls.append({"client_id": client_id, "redirect": redirect, "code": code, **flow})
        return google.GoogleIdentity(sub=sub, email=email, name="Guest")

    monkeypatch.setattr(google, "exchange_code", exchange)
    return calls


async def google_signin(client: httpx.AsyncClient) -> httpx.Response:
    """Start, come back from Google with the right state; returns the redirect to the app."""
    start = await client.get("/auth/google/start")
    assert start.status_code == 303, start.text
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    return await client.get(f"/oauth/google/callback?state={state}&code=c0de")


def app_params(response: httpx.Response) -> dict[str, str]:
    assert response.status_code == 303, response.text
    url = urlparse(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}" == "http://app.test"
    return {k: v[0] for k, v in parse_qs(url.query).items()}


async def token_for(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    code = app_params(await google_signin(client))["login_code"]
    r = await client.post("/auth/google/exchange", json={"code": code})
    assert r.status_code == 200, r.text
    again = await client.post("/auth/google/exchange", json={"code": code})
    assert again.status_code == 401  # one-time
    body = r.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]


async def test_google_signin_creates_then_finds_the_user(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_google(monkeypatch, "g-guest-1", "guest1@gmail.com")
    async with running_app(google_settings(test_settings), []) as (client, _):
        assert (await client.get("/auth/providers")).json() == {"password": True, "google": True}
        h, user = await token_for(client)
        assert user["email"] == "guest1@gmail.com" and user["is_admin"] is False
        assert (await client.get("/auth/me", headers=h)).json()["id"] == user["id"]
        assert calls[0]["redirect"] == "http://localhost:8000/oauth/google/callback"
        assert calls[0]["code"] == "c0de" and calls[0]["verifier"]
        _, again = await token_for(client)
        assert again["id"] == user["id"]  # same Google account, same user
        # A Google-only user has no password to sign in with.
        r = await client.post("/auth/login", json={"email": "guest1@gmail.com", "password": ""})
        assert r.status_code == 401


async def test_google_signin_links_admin_by_email(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch, "g-admin", ADMIN[0])
    async with running_app(google_settings(test_settings), []) as (client, _):
        _, user = await token_for(client)
        assert user["email"] == ADMIN[0] and user["is_admin"] is True
        await login(client)  # the password still works for a linked account


async def test_google_callback_refusals(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch, "g-outsider", "outsider@gmail.com")
    settings = google_settings(test_settings, google_allowed_domains=["corp.example"])
    async with running_app(settings, []) as (client, _):
        # Not on the allow list.
        assert "not allowed" in app_params(await google_signin(client))["login_error"]
        # State that does not match the cookie (login CSRF), and no cookie at all.
        await client.get("/auth/google/start")
        bad = await client.get("/oauth/google/callback?state=forged&code=x")
        assert "could not be verified" in app_params(bad)["login_error"]
        client.cookies.clear()
        late = await client.get("/oauth/google/callback?state=s&code=x")
        assert "try again" in app_params(late)["login_error"]
        denied = await client.get("/oauth/google/callback?error=access_denied")
        assert app_params(denied)["login_error"] == "Google sign-in was cancelled"
        r = await client.post("/auth/google/exchange", json={"code": "made-up"})
        assert r.status_code == 401


async def test_google_off_and_password_off(test_settings: Settings) -> None:
    async with running_app(test_settings, []) as (client, _):
        assert (await client.get("/auth/providers")).json()["google"] is False
        assert (await client.get("/auth/google/start")).status_code == 404
    settings = google_settings(test_settings, password_login=False)
    async with running_app(settings, []) as (client, _):
        assert (await client.get("/auth/providers")).json() == {"password": False, "google": True}
        r = await client.post("/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
        assert r.status_code == 403


async def test_daily_message_limit(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch, "g-limited", "limited@gmail.com")
    settings = google_settings(test_settings, user_daily_messages=1)
    script = [AIMessage("first"), AIMessage("admin's")]
    async with running_app(settings, script) as (client, _):
        h, _user = await token_for(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        url = f"/threads/{t['id']}/messages"
        assert (await client.post(url, json={"content": "hi"}, headers=h)).status_code == 200
        r = await client.post(url, json={"content": "again"}, headers=h)
        assert r.status_code == 429 and "1 messages" in r.json()["detail"]
        retry = await client.post(f"/threads/{t['id']}/retry", headers=h)
        assert retry.status_code == 429
        admin = await login(client)  # admins are not limited
        at = (await client.post("/threads", json={}, headers=admin)).json()
        ok = await client.post(
            f"/threads/{at['id']}/messages", json={"content": "x"}, headers=admin
        )
        assert ok.status_code == 200


async def test_old_uploads_of_non_admins_are_deleted(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch, "g-uploader", "uploader@gmail.com")
    async with running_app(google_settings(test_settings), []) as (client, _):
        _, guest = await token_for(client)
        admin_id = (await client.get("/auth/me", headers=await login(client))).json()["id"]
        pool = client._transport.app.state.pool  # type: ignore[attr-defined]
        rows = [
            ("00000000-0000-0000-0000-0000000000a1", guest["id"], "2 days"),
            ("00000000-0000-0000-0000-0000000000a2", guest["id"], "1 hour"),
            ("00000000-0000-0000-0000-0000000000a3", admin_id, "2 days"),
        ]
        async with pool.connection() as conn:
            for doc_id, uid, age in rows:
                await conn.execute(
                    "INSERT INTO documents (id, user_id, filename, status, embed_model, "
                    "created_at) VALUES (%s, %s, 'f.txt', 'ready', 'm', now() - %s::interval)",
                    (doc_id, uid, age),
                )
        library = DocumentLibrary.__new__(DocumentLibrary)
        library.pool = pool
        assert await library.delete_older_than(24, admins=False) == 1
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT id::text FROM documents WHERE id::text LIKE '00000000-%' ORDER BY id"
            )
            left = [r["id"] for r in await cur.fetchall()]
            await conn.execute("DELETE FROM documents WHERE id::text LIKE '00000000-%'")
        assert left == [rows[1][0], rows[2][0]]
