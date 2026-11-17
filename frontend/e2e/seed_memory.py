"""Memory the REST API cannot write, for the end-to-end suite and local checks.

Imports a few items as a Jira and a GitHub connection would, and derives
auto-extracted facts from them (pending in a project that reviews facts
first). Everything else is seeded through the API by the tests themselves.

    uv run --directory ../backend python ../frontend/e2e/seed_memory.py <project_id>

The database is ``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL``
when set, otherwise ``SYNA_DATABASE_URL`` itself. Prints the ids it created as
JSON.
"""

import asyncio
import json
import os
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

from syna.db import SessionLocal
from syna.memory import service
from syna.memory.content import Author, SourceItem
from syna.memory.models import FactOrigin
from syna.search import indexing
from syna.workspaces.models import Project

JIRA = uuid.UUID("00000000-0000-4000-8000-00000000a001")
GITHUB = uuid.UUID("00000000-0000-4000-8000-00000000a002")


def connection(base: uuid.UUID, project: uuid.UUID) -> uuid.UUID:
    """One connection per project, so that seeding another project imports its own copies."""
    return uuid.uuid5(base, str(project))


ISSUES = [
    (
        "ATL-142",
        "Rotate the signing keys every 90 days",
        "The identity team agreed to rotate the token signing keys **every 90 days**.\n\n"
        "- Keys live in the vault under `auth/signing`\n"
        "- The old key stays valid for 24 hours after a rotation\n\n"
        "See the [runbook](https://example.com/runbooks/keys) for the steps.",
    ),
    (
        "ATL-151",
        "Okta is the first single sign-on tenant",
        "Okta goes live first; Azure AD follows once account linking lands.\n\n"
        "<script>alert('imported text is data')</script>",
    ),
    (
        "ATL-160",
        "Support hours move to 8:00 to 18:00 CET",
        "From December the support desk answers from 8:00 to 18:00 CET, Monday to Friday.",
    ),
]

FACTS = [
    ("Signing keys rotate every 90 days", "Token signing keys are rotated every 90 days.", 0),
    ("Old keys stay valid for a day", "After a rotation the old key stays valid for 24 hours.", 0),
    ("Okta first, Azure AD next", "Okta is the first SSO tenant; Azure AD comes after.", 1),
    ("Support desk hours", "Support answers from 8:00 to 18:00 CET on weekdays.", 2),
]


async def main(project_id: uuid.UUID) -> None:
    created: dict[str, list[str]] = {"sources": [], "facts": []}
    async with SessionLocal() as session:
        project = await session.get(Project, project_id)
        if project is None:
            sys.exit(f"No project {project_id}")
        now = datetime.now(UTC)
        sources = []
        for index, (key, title, body) in enumerate(ISSUES):
            result = await service.upsert_source_item(
                session,
                connection_id=connection(JIRA, project.id),
                project_id=project.id,
                level_rank=project.default_level_rank,
                source_type="jira",
                item=SourceItem(
                    external_id=key,
                    type="issue",
                    title=f"{key} {title}",
                    body=body,
                    url=f"https://example.atlassian.net/browse/{key}",
                    author=Author(name="Grace Hopper"),
                    updated_at=now - timedelta(days=3 - index),
                ),
            )
            sources.append(result.item)
        pull = await service.upsert_source_item(
            session,
            connection_id=connection(GITHUB, project.id),
            project_id=project.id,
            level_rank=project.default_level_rank,
            source_type="github",
            item=SourceItem(
                external_id="acme/atlas#213",
                type="pull_request",
                title="Add OIDC provider",
                body="Adds a generic OIDC provider with discovery, PKCE and state validation.",
                url="https://github.com/acme/atlas/pull/213",
                author=Author(name="Linus Torvalds"),
                updated_at=now - timedelta(hours=5),
            ),
        )
        sources.append(pull.item)
        created["sources"] = [str(item.id) for item in sources]
        for title, body, evidence in FACTS:
            fact = await service.create_fact(
                session,
                None,
                title=title,
                body=body,
                evidence_ids=[sources[evidence].id],
                origin=FactOrigin.AUTO,
            )
            created["facts"].append(str(fact.id))
        await session.commit()
        # The memory events index in the API process: make the items searchable here.
        await indexing.index_stale(session, workspace_id=project.workspace_id, limit=100)
        await session.commit()
    print(json.dumps(created))


if __name__ == "__main__":
    asyncio.run(main(uuid.UUID(sys.argv[1])))
