"""Pull requests as a GitHub connection brings them, for the end-to-end suite.

    uv run --directory ../backend python ../frontend/e2e/seed_pull_requests.py \
        <workspace_id> <project_id> <user_id> <json list of {number, title, ...metadata}>

Called again it updates them. No request leaves this machine: the connection points at a
closed local port. The database is that of the suite (see ``seed_connections.py``).
"""

import asyncio
import json
import os
import secrets
import sys
import uuid
from datetime import UTC, datetime

from sqlalchemy import make_url, select

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

import syna.connections.engine  # noqa: F401  (first: the domains import each other)
from syna.connections.models import Connection, ConnectionScope, ConnectionState
from syna.databases import pull_requests
from syna.db import SessionLocal
from syna.memory import service
from syna.memory.content import Author, SourceItem

NAME = "Seeded pull requests"


async def main(workspace_id: str, project_id: str, user_id: str, given: str) -> None:
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        connection = await session.scalar(
            select(Connection).where(
                Connection.workspace_id == uuid.UUID(workspace_id), Connection.name == NAME
            )
        )
        if connection is None:
            connection = Connection(
                workspace_id=uuid.UUID(workspace_id),
                project_id=uuid.UUID(project_id),
                level_rank=0,
                hook_id=secrets.token_urlsafe(32),
                cursor={},
                secret_fields=[],
                scope=ConnectionScope.SHARED,
                connector_key="github",
                name=NAME,
                state=ConnectionState.PAUSED,
                config={"repositories": ["acme/web"], "api_url": "http://127.0.0.1:9"},
                created_by_id=uuid.UUID(user_id),
            )
            session.add(connection)
            await session.flush()
        for pull in json.loads(given):
            if pull.get("merged"):
                pull["merged_at"] = now.isoformat()
            number, title = pull.pop("number"), pull.pop("title")
            await service.upsert_source_item(
                session,
                connection_id=connection.id,
                project_id=uuid.UUID(project_id),
                level_rank=0,
                source_type="github",
                item=SourceItem(
                    external_id=f"acme/web#{number}",
                    type="pull_request",
                    title=title,
                    body="",
                    url=f"https://github.com/acme/web/pull/{number}",
                    author=Author(name="ada"),
                    created_at=now,
                    updated_at=now,
                    metadata={"repository": "acme/web", "number": number, "state": "open", **pull},
                ),
            )
        await pull_requests.imported(session, connection.id)
        await session.commit()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
