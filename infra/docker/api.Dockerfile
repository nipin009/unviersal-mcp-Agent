# Nexus API + agent + MCP clients. Stdio MCP servers run inside this container, so it carries
# Python (uv), Node (npx servers), Chromium (Playwright) and git (git server). Ollama stays on
# the host.
FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    NPM_CONFIG_UPDATE_NOTIFIER=false

RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates gnupg git \
 && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
 && apt-get install -y --no-install-recommends nodejs \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /uvx /usr/local/bin/

RUN useradd --create-home --uid 10001 nexus
WORKDIR /app

# Python dependencies first (cached layer), then the code.
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/pyproject.toml
COPY mcp_servers/nexus_core/pyproject.toml mcp_servers/nexus_core/pyproject.toml
RUN mkdir -p backend/src/nexus mcp_servers/nexus_core/src/nexus_core \
 && touch backend/src/nexus/__init__.py mcp_servers/nexus_core/src/nexus_core/__init__.py \
 && uv sync --frozen --no-dev --all-packages --no-install-workspace
COPY backend backend
COPY mcp_servers mcp_servers
COPY config config
COPY infra/mcp infra/mcp
COPY frontend/e2e/fixtures frontend/e2e/fixtures
RUN uv sync --frozen --no-dev --all-packages
ENV PATH=/app/.venv/bin:$PATH

# Pre-fetch the MCP servers pinned in config/mcp_servers.yaml so first use needs no download.
# Keep these versions in sync with that file.
# Browser system libraries as root; the browser itself in the nexus user's default cache
# (~/.cache/ms-playwright): MCP stdio servers get a minimal environment, so a custom
# PLAYWRIGHT_BROWSERS_PATH would not reach the Playwright server.
RUN npx -y playwright@1.66.0-alpha-2026-11-18 install-deps chromium
USER nexus
RUN npm cache add @modelcontextprotocol/server-filesystem@2.4.1 mcp-searxng@2.12.0 \
        @playwright/mcp@0.0.86 \
 && npx -y playwright@1.66.0-alpha-2026-11-18 install chromium
RUN cd /app && uv tool run --quiet --python=3.12 \
        --overrides=infra/mcp/postgres-mcp-overrides.txt postgres-mcp==0.3.0 --help >/dev/null \
 && uv tool run --quiet mcp-server-git==2026.12.5 --help >/dev/null
# DuckDB's Excel reader (the analysis server cannot download extensions at run time), and git
# access to repositories mounted with another owner (docker-compose mounts one read-only).
RUN python -c "import duckdb; duckdb.connect().execute('INSTALL excel')" \
 && git config --global --add safe.directory '*'

USER root
RUN mkdir -p /app/data /app/workspace && chown -R nexus:nexus /app/data /app/workspace
USER nexus

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=120s --retries=5 \
  CMD curl -fsS http://127.0.0.1:8000/health/live || exit 1
CMD ["nexus", "serve", "--host", "0.0.0.0", "--port", "8000"]
