"""The backend of the end-to-end suite, isolated from the development one.

Recreates the ``syna_e2e`` database (or ``SYNA_E2E_DATABASE``) on the
PostgreSQL server of ``SYNA_DATABASE_URL``, applies the migrations and serves
the API on port 8020 (or ``SYNA_E2E_API_PORT``) with a known setup token, next
to the worker that runs the background jobs (reading uploaded files, imports).
Run it from the backend environment, after syncing its dependencies
(playwright.config.ts does both):

    uv sync && uv run --directory ../backend python ../frontend/e2e/stack.py

With ``SYNA_E2E_KEEP_DATABASE`` set, the database of an earlier run is kept.
"""

import os
import signal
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
    # SYNA_E2E_KEEP_DATABASE keeps what an earlier run left, to check that the suite
    # copes with it the way a retry must (playwright.config.ts). Only the heartbeat of
    # the earlier stack's worker goes: that worker is gone.
    if os.environ.get("SYNA_E2E_KEEP_DATABASE"):
        with psycopg.connect(
            server.set(drivername="postgresql", database=DATABASE).render_as_string(
                hide_password=False
            ),
            autocommit=True,
        ) as db:
            db.execute("DELETE FROM procrastinate_workers")
    else:
        with psycopg.connect(
            maintenance.render_as_string(hide_password=False), autocommit=True
        ) as db:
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
        # The seeded connections point at a closed local port.
        "SYNA_CONNECTOR_ALLOWED_HOSTS": "127.0.0.1",
        # The single sign-on tests point an identity provider at e2e/oidc-provider.ts.
        "SYNA_OIDC_ALLOWED_HOSTS": "127.0.0.1",
        # e2e/linked-servers.spec.ts links a second stack on this machine.
        "SYNA_LINKED_ALLOWED_HOSTS": "127.0.0.1",
    }
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)
    # The worker and the API live and die with this process, which Playwright stops.
    children = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; from syna.cli import main; sys.exit(main(['worker']))",
            ],
            env=env,
        ),
        subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "syna.main:app", "--port", API_PORT], env=env
        ),
    ]

    def stop(*_: object) -> None:
        for child in children:
            child.terminate()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # The API leaving ends the stack; the worker follows.
    children[1].wait()
    stop()
    for child in children:
        child.wait()


if __name__ == "__main__":
    main()
