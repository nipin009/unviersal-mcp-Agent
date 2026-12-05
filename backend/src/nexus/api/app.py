"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from nexus import __version__
from nexus.api import health
from nexus.config import Settings, get_settings
from nexus.db.pool import create_pool
from nexus.observability.logging import configure_logging, get_logger

log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = create_pool(settings.database_url)
        try:
            await pool.open(wait=True, timeout=10)
        except Exception as exc:
            log.warning("database_unavailable", error=str(exc))
        app.state.pool = pool
        app.state.settings = settings
        log.info("nexus_started", version=__version__, env=settings.env)
        try:
            yield
        finally:
            await pool.close()

    app = FastAPI(title="Nexus", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    return app


app = create_app()
