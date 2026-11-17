# Image of the API, the worker and the migrations: same code, different command.
# Build from the repository root: docker build -f docker/backend.Dockerfile .

FROM ghcr.io/astral-sh/uv:0.12.1 AS uv

FROM python:3.12-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12
WORKDIR /app

# Third-party dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY connectors connectors
COPY backend/pyproject.toml backend/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --all-packages --no-install-workspace

# Then the workspace itself: backend, connector SDK and every connector, so the
# connectors' entry points are discovered at startup.
COPY backend/src backend/src
COPY backend/alembic.ini backend/alembic.ini
COPY backend/migrations backend/migrations
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --all-packages \
    && python -m compileall -q backend/src packages connectors

# Debian trixie, pinned: its postgresql-client-17 matches the server (pgvector/pgvector:pg17).
FROM python:3.12-slim-trixie
# git: the Git repository connector reads repositories with it. pg_dump and pg_restore
# for `syna backup`, of the server's major version.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 syna \
    && useradd --system --uid 10001 --gid syna --home-dir /app --no-create-home syna \
    && mkdir -p /var/lib/syna/storage /var/cache/syna/connectors \
    && chown syna:syna /var/lib/syna/storage \
    && chown syna:syna /var/cache/syna/connectors \
    && chmod 700 /var/cache/syna/connectors
COPY --from=build --chown=root:root /app /app
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/syna-entrypoint
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    SYNA_STORAGE_DIR=/var/lib/syna/storage \
    SYNA_CONNECTOR_CACHE_DIR=/var/cache/syna/connectors
WORKDIR /app/backend
USER syna
ENTRYPOINT ["syna-entrypoint"]
CMD ["uvicorn", "syna.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
