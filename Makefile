BACKEND := uv run --directory backend
# Use the CI duration-balanced file shards, with a separate database per process.
TEST_PROCESSES ?= $(shell python3 -c 'import os; print(min(8, os.cpu_count() or 1))')

API_PORT ?= 8010

.PHONY: dev db-up migrate api worker demo test lint format openapi

# Everything needed to work on Syna, in one terminal: the database, its migrations, the
# API with reload, the worker and the web app on http://localhost:5180. Ctrl+C stops all
# but the database.
dev: db-up
	uv sync
	$(MAKE) migrate
	pnpm --dir frontend install --frozen-lockfile
	@trap 'exit 130' INT TERM; trap 'kill $$api $$worker $$web 2>/dev/null' EXIT; \
	$(MAKE) api & api=$$!; $(MAKE) worker & worker=$$!; \
	SYNA_API_URL=http://localhost:$(API_PORT) pnpm --dir frontend dev & web=$$!; wait

db-up:
	docker compose up -d --wait db

migrate:
	$(BACKEND) alembic upgrade head

api:
	$(BACKEND) uvicorn syna.main:app --reload --port $(API_PORT)

worker:
	$(BACKEND) syna worker

# Demo accounts and the sample company, to try Syna locally (see `syna demo seed --help`).
demo:
	$(BACKEND) syna demo seed

test:
	uv sync --locked
	.github/scripts/run_shard.sh backend 1 1 $(TEST_PROCESSES)

lint:
	uv run ruff format --check .
	uv run ruff check .

format:
	uv run ruff format .
	uv run ruff check --fix .

openapi:
	$(BACKEND) python scripts/export_openapi.py

# Version, changelog, commit and tag of a release: make release VERSION=1.2.3
.PHONY: release

release:
	.github/scripts/prepare_release.sh "$(VERSION)"

# Public site and documentation (website/), built into website/dist; dev serves port 4321.
.PHONY: website website-dev

website:
	pnpm --dir website install --frozen-lockfile
	pnpm --dir website build

website-dev:
	pnpm --dir website install --frozen-lockfile
	pnpm --dir website dev

# --- Production (docker-compose.prod.yml, configured by .env.production) ---

# The published images (SYNA_IMAGE_PREFIX and SYNA_VERSION in the env file), or with
# BUILD=1 (`make up BUILD=1`) images built from this checkout.
SYNA_ENV_FILE ?= .env.production
PROD := SYNA_ENV_FILE=$(SYNA_ENV_FILE) docker compose -f docker-compose.prod.yml $(if $(BUILD),-f docker-compose.build.yml) --env-file $(SYNA_ENV_FILE)

.PHONY: up down logs upgrade setup-token env-check

# Fails while a required value is empty or still a <placeholder>. SYNA_IMAGE_PREFIX is
# checked only without BUILD=1: empty means local images, and a build never pulls.
# The value is the last KEY=value line, without spaces, quotes or a trailing comment.
env-check:
	@test -f $(SYNA_ENV_FILE) || { echo "Missing $(SYNA_ENV_FILE): cp .env.production.example $(SYNA_ENV_FILE) and fill it in"; exit 1; }
	@value() { sed -n "s/^$$1[[:space:]]*=[[:space:]]*//p" $(SYNA_ENV_FILE) | tail -n 1 | sed "/^[\"']/!{s/^#.*//; s/[[:space:]]#.*//;}; s/[[:space:]]*$$//; s/^[\"']//; s/[\"']$$//"; }; \
	for key in SYNA_SECRET_KEY POSTGRES_PASSWORD; do \
		case "$$(value $$key)" in ""|"<"*">") echo "Set $$key in $(SYNA_ENV_FILE): it is empty or still a placeholder"; exit 1;; esac; \
	done; \
	if [ -z "$(BUILD)" ]; then \
		case "$$(value SYNA_IMAGE_PREFIX)" in *"<"*">"*) echo "SYNA_IMAGE_PREFIX in $(SYNA_ENV_FILE) is still a placeholder: use ghcr.io/usesyna/ or your own registry"; exit 1;; esac; \
	fi

up: env-check
	$(PROD) up -d $(if $(BUILD),--build) --wait

down: env-check
	$(PROD) down

logs: env-check
	$(PROD) logs -f --tail 100

# Pull the latest code and images (or rebuild them), migrate and restart.
upgrade: env-check
	git pull --ff-only
	$(if $(BUILD),$(PROD) build --pull,$(PROD) pull)
	$(PROD) up -d --wait

# The token asked by the first-time setup page.
setup-token: env-check
	$(PROD) exec api syna admin setup-token
