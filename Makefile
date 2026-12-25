.PHONY: deploy prod prod-down demo demo-down phoenix seed up down logs sync lint fmt type test test-int check serve web web-build e2e

up:        ## start postgres + searxng
	docker compose up -d --wait
seed:      ## (re)apply DB roles + demo dataset to a running stack
	docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U nexus -d nexus < infra/postgres/init/01-extensions.sql
	docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U nexus -d nexus < infra/postgres/init/02-demo-data.sql
down:
	docker compose --profile observability --profile app down
prod:      ## build + run the whole app in Docker on http://localhost:8080 (Ollama on the host)
	docker compose --profile app up -d --build --wait
prod-down:
	docker compose --profile app down
demo:      ## public demo: the Docker app + Ollama container for embeddings (see README)
	docker compose --profile demo up -d ollama
	docker compose exec ollama ollama pull nomic-embed-text
	docker compose --profile app --profile demo up -d --build --wait
demo-down:
	docker compose --profile app --profile demo down
deploy:    ## install or update Hugo on a server: make deploy HOST=ubuntu@1.2.3.4 [KEY=path]
	infra/deploy/push.sh "$(HOST)" "$(KEY)"
phoenix:   ## optional trace viewer on http://localhost:6006 (set NEXUS_OTEL_ENDPOINT)
	docker compose --profile observability up -d phoenix
logs:
	docker compose logs -f --tail=100
sync:      ## Python + frontend dependencies
	uv sync --all-packages
	cd frontend && npm install
lint:
	uv run ruff check .
fmt:
	uv run ruff format . && uv run ruff check --fix .
type:
	uv run mypy backend/src mcp_servers/nexus_core/src
test:      ## unit tests only
	uv run pytest -m "not integration"
test-int:  ## needs `make up`
	uv run pytest -m integration
check: lint type test
serve:
	uv run nexus serve --reload
web:       ## frontend dev server (http://localhost:5173), proxies /api to :8000
	cd frontend && npm run dev
web-build:
	cd frontend && npm run build
e2e:       ## browser end-to-end test against the real stack (needs make up + Ollama)
	cd frontend && npx playwright test
