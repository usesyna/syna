"""How fast the first requests of a screen answer: home, sidebar, project, page, database.

    export SYNA_DATABASE_URL=postgresql+psycopg://syna:syna@localhost:5440/syna_test_bench
    uv run python scripts/bench_databases.py seed --rows 10000
    uv run python scripts/bench_requests.py

It calls the API in this process, over one database connection, signed in as a person of the
benchmark workspace (``bench_databases.py seed`` makes it). Every line gives the statements
sent, the median time of the first ten calls and of those after thirty, the processor time,
and what PostgreSQL reports for the same statements asked once more: how long it plans and
executes them. It only works on a database whose name starts with ``syna_test``.
"""

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path

os.environ["SYNA_DB_POOL_SIZE"] = "2"
os.environ["SYNA_DB_MAX_OVERFLOW"] = "0"

from bench_databases import (
    Recorder,
    explain,
    page_titled,
    people_of,
    require_bench_database,
    require_connected,
)
from sqlalchemy import event


async def run(args: argparse.Namespace) -> None:
    from httpx import ASGITransport, AsyncClient

    from syna.auth.principal import SESSION_COOKIE
    from syna.auth.service import create_session
    from syna.db import SessionLocal, engine
    from syna.main import app
    from syna.pages.models import Page

    async with SessionLocal() as session:
        await require_connected(session)
        person = (await people_of(session))[args.person]
        token = await create_session(session, person)
        database = await session.get_one(Page, await page_titled(session, args.database))
        await session.commit()
    prefix = "/api/v1"
    paths = {
        "me": f"{prefix}/auth/me",
        "home": f"{prefix}/me/home",
        "sidebar": f"{prefix}/workspaces/{database.workspace_id}/sidebar",
        "page tree": f"{prefix}/projects/{database.project_id}/pages",
        "page": f"{prefix}/pages/{database.id}",
        "database": f"{prefix}/databases/{database.id}",
        "database rows": f"{prefix}/databases/{database.id}/query",
        "search": f"{prefix}/search?q=falcon",
    }
    results = []
    print(
        f"{'':16}{'status':>7}{'stmts':>6}{'first ms':>9}{'later ms':>9}{'cpu ms':>8}"
        f"{'plan ms':>9}{'exec ms':>9}"
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://bench", cookies={SESSION_COOKIE: token}
    ) as client:
        for name, path in paths.items():
            if args.only and name not in args.only:
                continue
            recorder = Recorder()
            event.listen(engine.sync_engine, "before_cursor_execute", recorder)
            walls, cpus = [], []
            for _ in range(args.calls):
                recorder.sent.clear()
                wall, cpu = time.perf_counter(), time.process_time()
                response = await client.get(path)
                walls.append((time.perf_counter() - wall) * 1000)
                cpus.append((time.process_time() - cpu) * 1000)
            event.remove(engine.sync_engine, "before_cursor_execute", recorder)
            planning, execution, _ = await explain(recorder.sent, args.show == name)
            early, late = walls[1:11], walls[30:] or walls[1:]
            result = {
                "name": name,
                "status": response.status_code,
                "statements": len(recorder.sent),
                "first": statistics.median(early),
                "later": statistics.median(late),
                "cpu": statistics.median(cpus[30:] or cpus),
                "planning": planning,
                "execution": execution,
            }
            results.append(result)
            print(
                f"{name:16}{result['status']:>7}{result['statements']:>6}{result['first']:>9.1f}"
                f"{result['later']:>9.1f}{result['cpu']:>8.1f}{planning:>9.1f}{execution:>9.1f}",
                flush=True,
            )
    if args.json:
        args.json.write_text(json.dumps(results, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--calls", type=int, default=60)
    parser.add_argument("--person", type=int, default=2, help="which person of the workspace")
    parser.add_argument("--database", default="Bench 10000")
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--show", help="print the slow plans of this request")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    require_bench_database()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
