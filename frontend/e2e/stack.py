"""The backend of the end-to-end suite, isolated from the development one.

Recreates the ``syna_e2e`` database (or ``SYNA_E2E_DATABASE``) on the
PostgreSQL server of ``SYNA_DATABASE_URL``, applies the migrations and serves
the API on port 8020 (or ``SYNA_E2E_API_PORT``) with a known setup token. Run
it from the backend environment, after syncing its dependencies
(playwright.config.ts does both):

    uv sync && uv run --directory ../backend python ../frontend/e2e/stack.py
"""

import os
import subprocess
import sys

import psycopg
from psycopg import sql
from sqlalchemy import make_url

from syna.config import Settings

DATABASE = os.environ.get("SYNA_E2E_DATABASE", "syna_e2e")
API_PORT = os.environ.get("SYNA_E2E_API_PORT", "8020")
WEB_URL = os.environ.get("SYNA_E2E_WEB_URL", "http://localhost:5190")
SETUP_TOKEN = "e2e-setup-token"


def main() -> None:
    server = make_url(Settings().database_url)
    maintenance = server.set(drivername="postgresql", database="postgres")
    with psycopg.connect(maintenance.render_as_string(hide_password=False), autocommit=True) as db:
        name = sql.Identifier(DATABASE)
        db.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        db.execute(sql.SQL("CREATE DATABASE {}").format(name))

    env = os.environ | {
        "SYNA_DATABASE_URL": server.set(database=DATABASE).render_as_string(hide_password=False),
        "SYNA_SETUP_TOKEN": SETUP_TOKEN,
        "SYNA_PUBLIC_BASE_URL": WEB_URL,
        "SYNA_CORS_ORIGINS": "",
        # The model settings test points a provider at this machine on purpose.
        "SYNA_LLM_ALLOWED_HOSTS": "127.0.0.1",
        # The single sign-on tests point an identity provider at e2e/oidc-provider.ts.
        "SYNA_OIDC_ALLOWED_HOSTS": "127.0.0.1",
    }
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)
    # Replace this process, so stopping it stops the API.
    os.execve(
        sys.executable,
        [sys.executable, "-m", "uvicorn", "syna.main:app", "--port", API_PORT],
        env,
    )


if __name__ == "__main__":
    main()
