BACKEND := uv run --directory backend

.PHONY: db-up migrate api worker test lint format openapi

db-up:
	docker compose up -d --wait db

migrate:
	$(BACKEND) alembic upgrade head

api:
	$(BACKEND) uvicorn syna.main:app --reload --port 8010

worker:
	$(BACKEND) syna worker

test:
	$(BACKEND) pytest

lint:
	uv run ruff format --check .
	uv run ruff check .

format:
	uv run ruff format .
	uv run ruff check --fix .

openapi:
	$(BACKEND) python scripts/export_openapi.py
