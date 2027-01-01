# syntax=docker/dockerfile:1.27
# Image of the API, the worker and the migrations: same code, different command.
# Build from the repository root: docker build -f docker/backend.Dockerfile .

FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.12.16-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12
WORKDIR /app

# Third-party dependencies first, from the lockfile and the package manifests only,
# so that a change to the code reuses this layer.
COPY --parents pyproject.toml uv.lock backend/pyproject.toml packages/*/pyproject.toml connectors/*/pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --all-packages --no-install-workspace

# Then the workspace itself: backend, connector SDK and every connector, so the
# connectors' entry points are discovered at startup.
COPY packages packages
COPY connectors connectors
COPY backend/alembic.ini backend/alembic.ini
COPY backend/migrations backend/migrations
COPY backend/src backend/src
# uv notes when it installed each workspace package (uv_cache.json): without that note
# the environment stays byte-identical while the dependencies do, and so does its layer.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --all-packages \
    && find .venv -name uv_cache.json -delete \
    && sed -i '/\/uv_cache\.json,/d' .venv/lib/python3.12/site-packages/*.dist-info/RECORD \
    && python -m compileall -q backend/src packages connectors

# Debian trixie, pinned: its postgresql-client-17 matches the server (pgvector/pgvector:pg17).
FROM python:3.12.16-slim-trixie
# git: the Git repository connector reads repositories with it. pg_dump and pg_restore
# for `syna backup`, of the server's major version. Tesseract, with English and Italian:
# it reads scans and photos of documents.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git openssh-client postgresql-client-17 \
        tesseract-ocr tesseract-ocr-ita \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 syna \
    && useradd --system --uid 10001 --gid syna --home-dir /app --no-create-home syna \
    && mkdir -p /var/lib/syna/storage /var/lib/syna/atlassian \
        /var/cache/syna/connectors /var/cache/syna/atlassian \
    && chown syna:syna /var/lib/syna/storage \
    && chown syna:syna /var/cache/syna/connectors /var/cache/syna/atlassian \
    && chmod 700 /var/cache/syna/connectors /var/cache/syna/atlassian
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/syna-entrypoint
COPY LICENSE /app/LICENSE
# The environment apart from the code: a change to the code leaves this layer as it is.
COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/packages /app/packages
COPY --from=build /app/connectors /app/connectors
COPY --from=build /app/backend /app/backend
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    SYNA_STORAGE_DIR=/var/lib/syna/storage \
    SYNA_CONNECTOR_CACHE_DIR=/var/cache/syna/connectors \
    SYNA_ATLASSIAN_IMPORT_WORK_DIR=/var/cache/syna/atlassian
WORKDIR /app/backend
USER syna
# The API's own check; the worker and the migrations have their own in docker-compose.prod.yml.
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"]
ENTRYPOINT ["syna-entrypoint"]
# idle connections stay open for longer than caddy keeps them (two minutes): closed here first, a
# request sent in that moment is lost and who saved something gets a 502.
CMD ["uvicorn", "syna.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "130", "--proxy-headers", "--forwarded-allow-ips", "*"]
