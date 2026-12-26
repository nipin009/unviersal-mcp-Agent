"""Versioned SQL migrations for Nexus' own tables, applied at startup.

LangGraph's checkpointer manages its own tables (`AsyncPostgresSaver.setup()`); these are the
application tables. Each migration runs once, in order, inside a transaction, recorded in
`nexus_migrations`. A plain runner keeps the schema obvious and avoids an ORM layer for what
is a handful of tables.
"""

from __future__ import annotations

from nexus.db.pool import Pool
from nexus.observability.logging import get_logger

log = get_logger(__name__)

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "users, threads, audit log",
        """
        CREATE EXTENSION IF NOT EXISTS pgcrypto;
        CREATE TABLE users (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email         TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            display_name  TEXT NOT NULL DEFAULT '',
            is_admin      BOOLEAN NOT NULL DEFAULT false,
            is_active     BOOLEAN NOT NULL DEFAULT true,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE TABLE threads (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title       TEXT NOT NULL DEFAULT 'New conversation',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX threads_user_idx ON threads (user_id, updated_at DESC);
        CREATE TABLE audit_log (
            id           BIGSERIAL PRIMARY KEY,
            at           TIMESTAMPTZ NOT NULL DEFAULT now(),
            user_id      UUID REFERENCES users(id) ON DELETE SET NULL,
            thread_id    UUID,
            tool_call_id TEXT,
            server       TEXT,
            tool         TEXT NOT NULL,
            risk         TEXT,
            -- decision: auto | approved | approved_session | edited | rejected | blocked
            decision     TEXT NOT NULL,
            status       TEXT NOT NULL,  -- success | error | skipped
            duration_ms  INTEGER,
            args         JSONB,          -- redacted
            error        TEXT
        );
        CREATE INDEX audit_user_idx ON audit_log (user_id, at DESC);
        CREATE INDEX audit_thread_idx ON audit_log (thread_id, at);
        """,
    ),
    (
        2,
        "encrypted OAuth grants for remote MCP servers",
        """
        CREATE TABLE oauth_grants (
            server        TEXT PRIMARY KEY,
            owner_user_id UUID REFERENCES users(id) ON DELETE CASCADE,
            ciphertext    BYTEA NOT NULL,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """,
    ),
    (
        3,
        "agent runs (metrics for the activity dashboard)",
        """
        CREATE TABLE runs (
            id            UUID PRIMARY KEY,
            thread_id     UUID,
            user_id       UUID REFERENCES users(id) ON DELETE CASCADE,
            kind          TEXT NOT NULL,              -- message | approval
            status        TEXT NOT NULL,              -- running | completed | awaiting_approval
                                                      -- | error | cancelled
            started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
            ended_at      TIMESTAMPTZ,
            duration_ms   INTEGER,
            model         TEXT,
            llm_calls     INTEGER NOT NULL DEFAULT 0,
            llm_ms        INTEGER NOT NULL DEFAULT 0,
            input_tokens  INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            tool_calls    INTEGER NOT NULL DEFAULT 0,
            tool_errors   INTEGER NOT NULL DEFAULT 0,
            error         TEXT,
            trace_id      TEXT
        );
        CREATE INDEX runs_started_idx ON runs (started_at DESC);
        CREATE INDEX runs_user_idx ON runs (user_id, started_at DESC);
        ALTER TABLE audit_log ADD COLUMN run_id UUID;
        CREATE INDEX audit_at_idx ON audit_log (at DESC);
        """,
    ),
    (
        4,
        "uploaded documents (PDF) with chunk embeddings",
        """
        CREATE EXTENSION IF NOT EXISTS vector;
        CREATE TABLE documents (
            id           UUID PRIMARY KEY,
            user_id      UUID REFERENCES users(id) ON DELETE CASCADE,
            thread_id    UUID REFERENCES threads(id) ON DELETE CASCADE,
            filename     TEXT NOT NULL,
            status       TEXT NOT NULL,          -- processing | ready | error
            error        TEXT,
            pages        INTEGER NOT NULL DEFAULT 0,
            chunks       INTEGER NOT NULL DEFAULT 0,
            size_bytes   INTEGER NOT NULL DEFAULT 0,
            embed_model  TEXT NOT NULL,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            ready_at     TIMESTAMPTZ
        );
        CREATE INDEX documents_user_idx ON documents (user_id, created_at DESC);
        CREATE INDEX documents_thread_idx ON documents (thread_id);
        CREATE TABLE document_pages (
            document_id  UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page         INTEGER NOT NULL,
            text         TEXT NOT NULL,
            PRIMARY KEY (document_id, page)
        );
        -- Untyped vector: the embedding model (and its dimension) is configurable. Search is an
        -- exact scan within one user's documents, which is fast at personal-library scale.
        CREATE TABLE document_chunks (
            id           BIGSERIAL PRIMARY KEY,
            document_id  UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            ord          INTEGER NOT NULL,
            page_start   INTEGER NOT NULL,
            page_end     INTEGER NOT NULL,
            text         TEXT NOT NULL,
            embedding    vector NOT NULL,
            tsv          tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
        );
        CREATE INDEX document_chunks_doc_idx ON document_chunks (document_id);
        CREATE INDEX document_chunks_tsv_idx ON document_chunks USING gin (tsv);
        """,
    ),
    (
        5,
        "run input/output text for the conversations view",
        """
        ALTER TABLE runs ADD COLUMN input TEXT, ADD COLUMN output TEXT;
        CREATE INDEX runs_thread_idx ON runs (thread_id, started_at);
        CREATE INDEX audit_run_idx ON audit_log (run_id);
        """,
    ),
    (
        6,
        "where model time goes: load / prompt / generation",
        """
        ALTER TABLE runs ADD COLUMN load_ms INTEGER NOT NULL DEFAULT 0,
                         ADD COLUMN prompt_ms INTEGER NOT NULL DEFAULT 0,
                         ADD COLUMN gen_ms INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        7,
        "model chosen per conversation ('provider:model'; NULL = the default model)",
        "ALTER TABLE threads ADD COLUMN model TEXT;",
    ),
    (
        8,
        "uploads of any kind: file kind and part unit; images kept for questions",
        """
        -- kind: pdf|image|docx|pptx|xlsx|text; unit: page|slide|sheet|part|image;
        -- notes: shown to the user, e.g. which pages were read by OCR
        ALTER TABLE documents ADD COLUMN kind TEXT NOT NULL DEFAULT 'pdf',
                              ADD COLUMN unit TEXT NOT NULL DEFAULT 'page',
                              ADD COLUMN notes TEXT;
        -- The picture itself (normalized JPEG), so later questions can look at it again.
        CREATE TABLE document_images (
            document_id  UUID PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            data         BYTEA NOT NULL
        );
        """,
    ),
    (
        9,
        "scheduled tasks: requests the agent runs by itself at set times",
        """
        -- at_time: 'HH:MM' local; days: daily | weekdays | weekends | 'mon,wed,fri'
        -- last_status: running | completed | interrupted | error | ...
        CREATE TABLE schedules (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title           TEXT NOT NULL,
            prompt          TEXT NOT NULL,
            at_time         TEXT NOT NULL,
            days            TEXT NOT NULL,
            timezone        TEXT NOT NULL,
            enabled         BOOLEAN NOT NULL DEFAULT true,
            next_run_at     TIMESTAMPTZ,
            last_run_at     TIMESTAMPTZ,
            last_thread_id  UUID,
            last_status     TEXT,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX schedules_user_idx ON schedules (user_id, created_at);
        CREATE INDEX schedules_due_idx ON schedules (next_run_at) WHERE enabled;
        """,
    ),
    (
        10,
        "unread conversations: a scheduled task's result the user hasn't opened yet",
        "ALTER TABLE threads ADD COLUMN unread BOOLEAN NOT NULL DEFAULT false;",
    ),
    (
        11,
        "one-time scheduled tasks (reminders): days = 'once' on a local date",
        "ALTER TABLE schedules ADD COLUMN on_date DATE;",
    ),
    (
        12,
        "uploaded files kept as uploaded, so the user can open them (pictures: document_images)",
        """
        CREATE TABLE document_files (
            document_id   UUID PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            content_type  TEXT NOT NULL,
            data          BYTEA NOT NULL
        );
        """,
    ),
    (
        13,
        "sign in with Google: users without a password, linked by Google's account id",
        """
        ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL;
        ALTER TABLE users ADD COLUMN google_sub TEXT UNIQUE;
        """,
    ),
    (
        14,
        "profile photo, a small picture as a data URL",
        "ALTER TABLE users ADD COLUMN avatar TEXT;",
    ),
    (
        15,
        "daily allowance of non-admin users; who a report file was made for",
        """
        CREATE TABLE daily_usage (
            user_id  UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            day      DATE NOT NULL,
            kind     TEXT NOT NULL,           -- question | upload | voice
            used     INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, day, kind)
        );
        CREATE INDEX daily_usage_day ON daily_usage (day, kind);
        CREATE TABLE report_files (
            path        TEXT NOT NULL,        -- as the reports server returns it: reports/x.png
            user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (path, user_id)
        );
        """,
    ),
    (
        16,
        "every user signs in to OAuth servers with their own account; private tool results",
        """
        ALTER TABLE oauth_grants DROP CONSTRAINT oauth_grants_pkey;
        CREATE UNIQUE INDEX oauth_grants_account
            ON oauth_grants (server, owner_user_id) NULLS NOT DISTINCT;
        -- private: the call read the user's own data (mail, uploads ...). Its result is never
        -- stored here, and nobody else sees its arguments or the answers built on it.
        ALTER TABLE audit_log ADD COLUMN private BOOLEAN NOT NULL DEFAULT false;
        ALTER TABLE audit_log ADD COLUMN result TEXT;
        UPDATE audit_log SET private = true WHERE server IN
            ('gmail', 'calendar', 'drive', 'google-tasks', 'google-docs', 'google-sheets',
             'notion', 'documents', 'filesystem', 'laptop', 'git', 'github')
            OR tool LIKE 'documents\\_\\_%';
        """,
    ),
    (
        17,
        "eval runs and their scores (admin page)",
        """
        CREATE TABLE eval_runs (
            id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            status         TEXT NOT NULL DEFAULT 'running' CHECK (status IN
                               ('running', 'completed', 'failed', 'stopped', 'interrupted')),
            source         TEXT NOT NULL,          -- 'admin' (the page) or 'cli'
            model          TEXT NOT NULL,
            tasks          TEXT[] NOT NULL,
            repeat         INTEGER NOT NULL DEFAULT 1,
            is_full        BOOLEAN NOT NULL,       -- every task, so it gets a verdict
            phase          TEXT,                   -- what it is doing now
            stop_requested BOOLEAN NOT NULL DEFAULT false,
            started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            heartbeat_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
            ended_at       TIMESTAMPTZ,
            summary        JSONB,                  -- scores with the weights of that time
            error          TEXT
        );
        -- runs share the workspace, the notes and the model: one at a time
        CREATE UNIQUE INDEX eval_runs_one_running ON eval_runs (status) WHERE status = 'running';
        CREATE INDEX eval_runs_started ON eval_runs (started_at DESC);
        CREATE TABLE eval_results (
            id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            run_id       UUID NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
            task         TEXT NOT NULL,
            attempt      INTEGER NOT NULL,
            request      TEXT NOT NULL,
            passed       BOOLEAN NOT NULL,
            failures     JSONB NOT NULL,
            scores       JSONB NOT NULL,
            judge_reason TEXT,
            seconds      DOUBLE PRECISION NOT NULL,
            steps        INTEGER NOT NULL,
            tool_calls   INTEGER NOT NULL,
            tool_errors  INTEGER NOT NULL,
            answer       TEXT NOT NULL,
            trace        JSONB NOT NULL,
            UNIQUE (run_id, task, attempt)
        );
        """,
    ),
    (
        18,
        "eval runs: the judge's reasons per metric, model time and tokens, the setup",
        """
        ALTER TABLE eval_results ADD COLUMN reasons JSONB NOT NULL DEFAULT '{}';
        ALTER TABLE eval_results ADD COLUMN timing JSONB NOT NULL DEFAULT '{}';
        UPDATE eval_results SET reasons = jsonb_build_object('groundedness', judge_reason)
            WHERE judge_reason IS NOT NULL;
        ALTER TABLE eval_results DROP COLUMN judge_reason;
        ALTER TABLE eval_runs ADD COLUMN setup JSONB NOT NULL DEFAULT '{}';
        """,
    ),
]


async def migrate(pool: Pool) -> list[int]:
    applied: list[int] = []
    async with pool.connection() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS nexus_migrations ("
            "version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
            "applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        # Serialize concurrent starters (several API workers) on an advisory lock.
        await conn.execute("SELECT pg_advisory_lock(727274)")
        try:
            cur = await conn.execute("SELECT version FROM nexus_migrations")
            done = {r["version"] for r in await cur.fetchall()}
            for version, name, sql in MIGRATIONS:
                if version in done:
                    continue
                async with conn.transaction():
                    # multi-statement script: must not be a prepared statement
                    await conn.execute(sql, prepare=False)
                    await conn.execute(
                        "INSERT INTO nexus_migrations (version, name) VALUES (%s, %s)",
                        (version, name),
                    )
                applied.append(version)
                log.info("migration_applied", version=version, name=name)
        finally:
            await conn.execute("SELECT pg_advisory_unlock(727274)")
    return applied
