"""Visitor mode through the API (real Postgres): start without signing in."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage
from nexus.config import Settings
from test_api import login, running_app

pytestmark = pytest.mark.integration


async def test_visitors_are_off_by_default(test_settings: Settings) -> None:
    settings = test_settings.model_copy(update={"visitors": False})
    async with running_app(settings, []) as (client, _):
        assert (await client.post("/auth/visitor")).status_code == 403


async def test_visitors_have_their_own_chats_and_the_daily_limit(test_settings: Settings) -> None:
    settings = test_settings.model_copy(
        update={"visitors": True, "user_daily_messages": 1, "guests_daily_messages": 0}
    )
    async with running_app(settings, [AIMessage("hello")]) as (client, _):
        people = []
        for _i in range(2):
            r = await client.post("/auth/visitor")
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["user"]["is_admin"] is False
            assert body["expires_in"] == 30 * 24 * 3600
            people.append({"Authorization": f"Bearer {body['access_token']}"})
        one, two = people
        thread = (await client.post("/threads", json={}, headers=one)).json()
        url = f"/threads/{thread['id']}"
        ok = await client.post(f"{url}/messages", json={"content": "hi"}, headers=one)
        assert ok.status_code == 200
        again = await client.post(f"{url}/messages", json={"content": "hi"}, headers=one)
        assert again.status_code == 429
        assert (await client.get(url, headers=two)).status_code == 404
        assert (await client.get("/threads", headers=two)).json() == []
        await login(client)  # the admin's password still works


async def test_one_address_cannot_make_endless_visitors(test_settings: Settings) -> None:
    settings = test_settings.model_copy(update={"visitors": True})
    async with running_app(settings, []) as (client, _):
        codes = [(await client.post("/auth/visitor")).status_code for _ in range(31)]
        assert codes == [200] * 30 + [429]
