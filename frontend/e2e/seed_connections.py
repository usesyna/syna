"""Connections in every state, with history, for the end-to-end suite and local checks.

The REST API creates drafts and activates them, but only a worker running real
syncs fills in the history, the errors and the restricted items. This script
writes them directly: a GitHub connection that is up to date with a history of
runs and items whose restriction was lifted, a Jira one stopped by refused
credentials, a Confluence one importing right now and a personal Linear one,
paused.

Their addresses point at a closed local port, so a worker that runs them by
mistake fails at once and never reaches a real service.

    uv run --directory ../backend python ../frontend/e2e/seed_connections.py \
        <workspace_id> <project_id> <user_id>

The database is ``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL``
when set, otherwise ``SYNA_DATABASE_URL`` itself. Prints the ids it created as
JSON.
"""

import asyncio
import json
import os
import secrets
import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import make_url

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

from syna.connections import engine
from syna.connections.models import (
    Connection,
    ConnectionRun,
    ConnectionScope,
    ConnectionState,
    RestrictedItem,
    RestrictionState,
    RunStatus,
    RunTrigger,
)
from syna.db import SessionLocal
from syna.memory import service
from syna.memory.content import Author, SourceItem
from syna.workspaces.models import Project

# A closed port: nothing listens there.
NOWHERE = "http://127.0.0.1:9"


def _connection(workspace_id, project, **values) -> Connection:
    connection = Connection(
        workspace_id=workspace_id,
        project_id=project.id,
        level_rank=values.pop("level_rank", project.default_level_rank),
        hook_id=secrets.token_urlsafe(32),
        cursor={},
        secret_fields=[],
        sync_interval_minutes=60,
        **values,
    )
    return connection


async def main(workspace_id: uuid.UUID, project_id: uuid.UUID, user_id: uuid.UUID) -> None:
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        project = await session.get(Project, project_id)
        if project is None:
            sys.exit(f"No project {project_id}")

        github = _connection(
            workspace_id,
            project,
            scope=ConnectionScope.SHARED,
            connector_key="github",
            name="Platform repositories",
            state=ConnectionState.ACTIVE,
            config={
                "repositories": ["acme/platform", "acme/web"],
                "start_date": None,
                "issues": True,
                "pull_requests": True,
                "comments": True,
                "api_url": NOWHERE,
            },
            last_success_at=now - timedelta(minutes=12),
            next_sync_at=now + timedelta(minutes=48),
            created_by_id=user_id,
        )
        engine.write_secrets(github, {"access_token": "github_pat_e2e"})

        jira = _connection(
            workspace_id,
            project,
            scope=ConnectionScope.SHARED,
            connector_key="jira",
            name="Support desk",
            state=ConnectionState.ERROR,
            config={"site_url": NOWHERE, "projects": ["SUP"], "comments": True},
            last_success_at=now - timedelta(days=2, hours=3),
            consecutive_failures=3,
            error_code="authentication_failed",
            error_message="Jira refused the API token.",
            error_fix="Enter valid credentials in the connection settings, then retry.",
            created_by_id=user_id,
        )
        engine.write_secrets(jira, {"email": "syna@example.com", "api_token": "expired"})

        confluence = _connection(
            workspace_id,
            project,
            scope=ConnectionScope.SHARED,
            connector_key="confluence",
            name="Company handbook",
            state=ConnectionState.ACTIVE,
            config={"site_url": NOWHERE, "spaces": ["HB"], "blog_posts": True, "comments": True},
            lease_token=uuid.uuid4(),
            lease_until=now + timedelta(minutes=30),
            created_by_id=user_id,
        )
        engine.write_secrets(confluence, {"email": "syna@example.com", "api_token": "token"})

        linear = _connection(
            workspace_id,
            project,
            scope=ConnectionScope.PERSONAL,
            owner_id=user_id,
            connector_key="linear",
            name="My Linear issues",
            state=ConnectionState.PAUSED,
            state_message="Paused: nothing is imported until someone resumes it.",
            config={"teams": ["ENG"], "comments": True},
            last_success_at=now - timedelta(hours=5),
            created_by_id=user_id,
        )
        engine.write_secrets(linear, {"api_key": "lin_api_e2e"})

        session.add_all([github, jira, confluence, linear])
        await session.flush()

        # The history of GitHub: newest first once listed.
        runs = [
            (RunTrigger.ACTIVATE, True, RunStatus.SUCCEEDED, 3 * 24 * 60, 412, 412, 0, 0, 0, []),
            (RunTrigger.SCHEDULE, False, RunStatus.SUCCEEDED, 2 * 24 * 60, 18, 3, 15, 0, 0, []),
            (
                RunTrigger.SCHEDULE,
                False,
                RunStatus.FAILED,
                24 * 60,
                40,
                2,
                30,
                0,
                2,
                [
                    {"external_id": "acme/platform#311", "message": "The body is too large."},
                    {"external_id": "acme/web#88", "message": "The author could not be read."},
                ],
            ),
            (RunTrigger.MANUAL, False, RunStatus.SUCCEEDED, 72, 9, 1, 8, 1, 0, []),
            (RunTrigger.SCHEDULE, False, RunStatus.SUCCEEDED, 12, 4, 0, 4, 0, 0, []),
        ]
        for (
            trigger,
            full,
            status,
            minutes_ago,
            seen,
            created,
            updated,
            deleted,
            failed,
            errors,
        ) in runs:
            started = now - timedelta(minutes=minutes_ago)
            session.add(
                ConnectionRun(
                    connection_id=github.id,
                    workspace_id=workspace_id,
                    trigger=trigger,
                    full=full,
                    status=status,
                    created_at=started,
                    finished_at=started + timedelta(seconds=40 if full else 6),
                    seen=seen,
                    created=created,
                    updated=updated,
                    deleted=deleted,
                    failed=failed,
                    errors=errors,
                    # Nothing outside the project: without it the details are withheld.
                    reach=[],
                    error_code="source_error" if status is RunStatus.FAILED else None,
                    message="Two items could not be stored." if failed else None,
                )
            )
        session.add(
            ConnectionRun(
                connection_id=confluence.id,
                workspace_id=workspace_id,
                trigger=RunTrigger.ACTIVATE,
                full=True,
                status=RunStatus.RUNNING,
                created_at=now - timedelta(minutes=2),
                seen=120,
                created=120,
            )
        )

        # Items GitHub imported; two of them were restricted and no longer are.
        top = 30
        lifted = []
        for index, (number, title, restricted) in enumerate(
            [
                (311, "Rotate the deploy keys", True),
                (318, "Incident review: queue backlog", True),
                (320, "Upgrade the build image", False),
            ]
        ):
            result = await service.upsert_source_item(
                session,
                connection_id=github.id,
                project_id=project.id,
                level_rank=top if restricted else project.default_level_rank,
                source_type="github",
                item=SourceItem(
                    external_id=f"acme/platform#{number}",
                    type="issue",
                    title=title,
                    body=f"Issue {number} of acme/platform.",
                    url=f"https://github.com/acme/platform/issues/{number}",
                    author=Author(name="Grace Hopper"),
                    updated_at=now - timedelta(hours=index + 1),
                ),
            )
            if restricted:
                session.add(
                    RestrictedItem(
                        connection_id=github.id,
                        item_id=result.item.id,
                        state=RestrictionState.LIFTED,
                        lifted_at=now - timedelta(hours=index + 2),
                    )
                )
                lifted.append(str(result.item.id))
        await session.commit()
        print(
            json.dumps(
                {
                    "github": str(github.id),
                    "jira": str(jira.id),
                    "confluence": str(confluence.id),
                    "linear": str(linear.id),
                    "lifted": lifted,
                }
            )
        )


if __name__ == "__main__":
    asyncio.run(main(*(uuid.UUID(value) for value in sys.argv[1:4])))
