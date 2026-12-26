"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from nexus import __version__
from nexus.agent.runs import RunManager
from nexus.api import (
    auth_routes,
    document_routes,
    eval_routes,
    file_routes,
    google_routes,
    health,
    memory_routes,
    metrics_routes,
    model_routes,
    oauth_routes,
    schedule_routes,
    server_routes,
    speech_routes,
    thread_routes,
)
from nexus.config import Settings, get_settings
from nexus.db.audit import PostgresAuditSink
from nexus.db.migrations import migrate
from nexus.db.pool import Pool, create_pool
from nexus.db.runs import PostgresRunStore
from nexus.db.usage import DailyUsage, FileOwners
from nexus.mcp.oauth import OAuthManager, PostgresTokenStore
from nexus.observability.logging import configure_logging, get_logger
from nexus.observability.tracing import configure_tracing, shutdown_tracing
from nexus.runtime import Runtime, open_document_library, open_memory_store, open_runtime
from nexus.schedules.runner import Scheduler
from nexus.security.auth import admin_ids, ensure_admin
from nexus.security.google import LoginCodes
from nexus.security.hardening import LoginThrottle, production_problems, security_headers
from nexus.speech import Transcriber

log = get_logger(__name__)

# (settings, checkpointer, audit sink) -> async context manager yielding a Runtime.
RuntimeFactory = Callable[..., AbstractAsyncContextManager[Runtime]]


async def _cancel(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def sweep_uploads(documents: Any, hours: int, every_s: float = 3600) -> None:
    """Delete files non-admin users uploaded more than `hours` ago, now and then hourly."""
    while True:
        try:
            removed = await documents.delete_older_than(hours, admins=False)
            if removed:
                log.info("uploads_swept", removed=removed, hours=hours)
        except Exception as exc:  # a failed sweep must not stop the next one
            log.warning("upload_sweep_failed", error=str(exc)[:200])
        await asyncio.sleep(every_s)


def _default_factory(settings: Settings, **kwargs: Any) -> AbstractAsyncContextManager[Runtime]:
    return open_runtime(settings, **kwargs)


def create_app(
    settings: Settings | None = None, *, runtime_factory: RuntimeFactory | None = None
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    configure_tracing(
        settings.otel_endpoint,
        settings.otel_service_name,
        settings.otel_capture_content,
        settings.otel_headers,
    )
    factory = runtime_factory or _default_factory

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.runtime = None
        app.state.oauth = None
        async with AsyncExitStack() as stack:
            pool: Pool = create_pool(settings.database_url)
            app.state.pool = pool
            stack.push_async_callback(pool.close)
            try:
                await pool.open(wait=True, timeout=10)
            except Exception as exc:
                log.error("database_unavailable", error=str(exc))
            else:
                await _start_runtime(app, stack, pool)
            log.info("nexus_started", version=__version__, agent=app.state.runtime is not None)
            stack.callback(shutdown_tracing)  # flush spans last
            yield

    async def _start_runtime(app: FastAPI, stack: AsyncExitStack, pool: Pool) -> None:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        await migrate(pool)
        await ensure_admin(pool, settings)
        checkpointer = AsyncPostgresSaver(pool)
        documents = open_document_library(pool, settings)
        if documents is not None:
            await documents.close_stale()
            if settings.upload_retention_hours > 0:
                hours = settings.upload_retention_hours
                sweeper = asyncio.create_task(sweep_uploads(documents, hours), name="sweeper")
                stack.push_async_callback(_cancel, sweeper)
        await checkpointer.setup()
        tokens = PostgresTokenStore(pool, settings.secret_key.get_secret_value())
        app.state.usage = DailyUsage(pool, settings)
        app.state.files = FileOwners(pool)
        app.state.oauth = OAuthManager(tokens, f"{settings.public_url.rstrip('/')}/oauth/callback")
        rt = await stack.enter_async_context(
            factory(
                settings,
                checkpointer=checkpointer,
                audit=PostgresAuditSink(pool, keep_private=settings.admin_sees_private),
                token_store=tokens,
                store=await open_memory_store(pool, settings),
                documents=documents,
                pool=pool if settings.scheduler_enabled else None,
                files=app.state.files.add,
            )
        )
        for admin in await admin_ids(pool):
            rt.hub.note_user(admin, True)
        run_store = PostgresRunStore(pool)
        await run_store.close_stale()
        runs = RunManager(
            rt.agent,
            rt.hub,
            rt.policy,
            on_complete=rt.after_turn,
            run_store=run_store,
            max_active=settings.max_active_runs,
        )
        stack.push_async_callback(runs.shutdown)
        app.state.runtime, app.state.runs = rt, runs
        rt.is_busy = runs.busy
        warmup = asyncio.create_task(rt.warm_up(), name="model-warmup")
        stack.push_async_callback(_cancel, warmup)
        app.state.scheduler = None
        if settings.scheduler_enabled:
            scheduler = Scheduler(
                pool, runs, rt.new_turn, settings.scheduler_interval_s, usage=app.state.usage
            )
            app.state.scheduler = scheduler
            stack.push_async_callback(scheduler.shutdown)
            loop = asyncio.create_task(scheduler.run_forever(), name="scheduler")
            stack.push_async_callback(_cancel, loop)

    if problems := production_problems(settings):
        raise RuntimeError("unsafe production settings:\n- " + "\n- ".join(problems))
    public_docs = settings.env != "prod"  # the API's own documentation pages
    app = FastAPI(
        title="Hugo",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if public_docs else None,
        redoc_url="/redoc" if public_docs else None,
        openapi_url="/openapi.json" if public_docs else None,
    )
    app.state.login_throttle = LoginThrottle()
    # New visitors: 30 an hour from one address (people behind one proxy share it), 200 in all.
    app.state.visitor_throttle = LoginThrottle(
        per_account=30, per_client=30, window_s=3600, per_account_anywhere=200
    )
    app.state.login_codes = LoginCodes()
    app.state.transcriber = (
        Transcriber(settings.speech_model, settings.data_dir / "models", settings.speech_language)
        if settings.speech_model
        else None
    )
    app.state.transcribing = set()
    app.middleware("http")(security_headers)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(auth_routes.router)
    app.include_router(google_routes.router)
    app.include_router(thread_routes.router)
    app.include_router(model_routes.router)
    app.include_router(server_routes.router)
    app.include_router(oauth_routes.router)
    app.include_router(memory_routes.router)
    app.include_router(metrics_routes.router)
    app.include_router(eval_routes.router)
    app.include_router(document_routes.router)
    app.include_router(file_routes.router)
    app.include_router(schedule_routes.router)
    app.include_router(speech_routes.router)
    return app


def __getattr__(name: str) -> Any:
    # `uvicorn nexus.api.app:app` builds the app lazily, so importing this module (tests, CLI)
    # doesn't spin up settings/logging as a side effect.
    if name == "app":
        return create_app()
    raise AttributeError(name)
