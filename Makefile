.PHONY: up down logs sync lint fmt type test test-int check serve

up:        ## start postgres + searxng
	docker compose up -d --wait
down:
	docker compose down
logs:
	docker compose logs -f --tail=100
sync:
	uv sync --all-packages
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
