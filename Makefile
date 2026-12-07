.PHONY: seed reset test eval metrics mcp api up down

# Build/populate the synthetic SQLite DB (M0: empty file; real seed data in M1).
seed:
	uv run python -m ticketdesk.db.seed

# Reset the DB to its seeded state.
reset:
	uv run python -m ticketdesk.db.reset

# Lint + types + tests. Model is mocked; no live LLM calls.
test:
	uv run ruff check .
	uv run mypy
	uv run pytest

# Real-model eval set. Costs money — run only when asked.
eval:
	uv run python -m ticketdesk.metrics.eval

# Metrics report: operational stats (from the DB) + latest intake-eval accuracy.
metrics:
	uv run python -m ticketdesk.metrics.report

# Run the MCP server over stdio.
mcp:
	uv run python -m ticketdesk.mcp_server

# Run the FastAPI service (the n8n-facing front door) on :8000 with reload.
api:
	uv run uvicorn ticketdesk.api.app:app --reload --port 8000

# Showcase stack: n8n + Mailpit.
up:
	docker compose up -d

down:
	docker compose down
