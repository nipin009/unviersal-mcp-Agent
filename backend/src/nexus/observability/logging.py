"""Structured logging (structlog) shared by API, agent and MCP layers."""

from __future__ import annotations

import logging
import sys

import structlog


def _worth_logging(record: logging.LogRecord) -> bool:
    """Not langchain-google-genai's notes about JSON schema keys Gemini has no use for: several
    per request, and nothing is lost ("$defs" are written out in place before)."""
    return "is not supported in schema, ignoring" not in record.getMessage()


def configure_logging(level: str = "INFO", json: bool = False) -> None:
    timestamper = structlog.processors.TimeStamper(fmt="iso", utc=True)
    shared: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        timestamper,
    ]
    # The pretty traceback prints every local variable: in a server's log that is users' text and
    # keys, and it took 134 s of a slow processor for one failed answer. Only in a terminal.
    renderers: list[structlog.types.Processor] = (
        [structlog.processors.format_exc_info, structlog.processors.JSONRenderer()]
        if json
        else [structlog.dev.ConsoleRenderer()]
        if sys.stderr.isatty()
        else [structlog.dev.ConsoleRenderer(exception_formatter=structlog.dev.plain_traceback)]
    )
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    handler = logging.StreamHandler(sys.stderr)  # stderr: never pollute stdio MCP channels
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, *renderers],
        )
    )
    logging.getLogger("langchain_google_genai._function_utils").addFilter(_worth_logging)
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)  # type: ignore[no-any-return]
