"""Searching conversations by title, message and answer."""

from __future__ import annotations

import uuid

import pytest
from nexus.config import Settings


@pytest.mark.integration
async def test_search_matches_titles_messages_and_answers(test_settings: Settings) -> None:
    from nexus.db import threads as store
    from nexus.db.migrations import migrate
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user

    pool = create_pool(test_settings.database_url)
    await pool.open()
    try:
        await migrate(pool)
        user = await create_user(pool, f"q{uuid.uuid4().hex[:8]}@test.local", "a long password!")
        other = await create_user(pool, f"q{uuid.uuid4().hex[:8]}@test.local", "a long password!")
        trip = await store.create_thread(pool, user.id, "Trip to Pune")
        bank = await store.create_thread(pool, user.id, "Untitled")
        await store.create_thread(pool, user.id, "50% off sale")
        theirs = await store.create_thread(pool, other.id, "Pune again")
        async with pool.connection() as conn:
            for tid, uid, inp, out in [
                (bank["id"], user.id, "When does the bank open?", "At 10 am."),
                (theirs["id"], other.id, "Pune weather", "Sunny."),
            ]:
                await conn.execute(
                    "INSERT INTO runs (id, thread_id, user_id, kind, status, input, output) "
                    "VALUES (%s, %s, %s, 'message', 'completed', %s, %s)",
                    (uuid.uuid4(), tid, uid, inp, out),
                )

        async def titles(q: str) -> list[str]:
            return [t["title"] for t in await store.list_threads(pool, user.id, q=q)]

        assert await titles("pune") == ["Trip to Pune"]  # not the other user's
        assert await titles("BANK") == ["Untitled"]  # a message
        assert await titles("10 am") == ["Untitled"]  # an answer
        assert await titles("50%") == ["50% off sale"]  # % is literal
        assert await titles("5_%") == []
        assert len(await titles("  ")) == 3  # blank: the latest
        assert trip["id"] != bank["id"]
    finally:
        await pool.close()
