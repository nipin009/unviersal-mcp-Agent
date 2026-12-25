# Hugo in one small container for Render's free plan (512 MB): the UI (nginx) and the API, with
# the servers of config/mcp_servers.light.yaml inside the API process. No Node, no browser.
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 MALLOC_ARENA_MAX=2
RUN apt-get update && apt-get install -y --no-install-recommends curl nginx-light \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/
RUN useradd --create-home --uid 10001 nexus
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/pyproject.toml
COPY mcp_servers/nexus_core/pyproject.toml mcp_servers/nexus_core/pyproject.toml
RUN mkdir -p backend/src/nexus mcp_servers/nexus_core/src/nexus_core \
 && touch backend/src/nexus/__init__.py mcp_servers/nexus_core/src/nexus_core/__init__.py \
 && uv sync --frozen --no-dev --all-packages --no-install-workspace
COPY backend backend
COPY mcp_servers mcp_servers
COPY config config
RUN uv sync --frozen --no-dev --all-packages
COPY --from=web /web/dist /usr/share/nginx/html
COPY infra/docker/nginx.conf infra/docker/headers.conf infra/render/start.sh /app/infra/
RUN mkdir -p data workspace && chown nexus:nexus data workspace
ENV PATH=/app/.venv/bin:$PATH
USER nexus
CMD ["sh", "/app/infra/start.sh"]
