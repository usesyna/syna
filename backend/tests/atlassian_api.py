"""An import of Confluence or Jira as an admin does it: upload, choose, confirm, read the report."""

import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from syna.atlassian_import import run
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianObject,
    AtlassianOutcome,
    AtlassianReader,
)
from syna.audiences.models import Audience, AudienceMember
from syna.comments.models import Comment, CommentThread
from syna.config import get_settings
from syna.databases.models import Database, DatabaseRow
from syna.imports.models import ImportAsset
from syna.pages import document
from syna.pages.models import Page, PageContributor, PageRevision
from syna.storage.models import Attachment
from syna.workspaces.models import Project, ProjectMember

from .conftest import Actor
from .search_support import run_jobs


@contextmanager
def at_work(monkeypatch: pytest.MonkeyPatch, folder: Path, processes: int = 1) -> Iterator[None]:
    """What an import works out goes in a folder of the test, and an error it did not expect is
    told: the log says only where, as in production."""
    settings = get_settings()
    monkeypatch.setattr(settings, "atlassian_import_work_dir", folder / "work")
    monkeypatch.setattr(settings, "atlassian_import_processes", processes)
    # What a test brings in is small, and would never need them.
    monkeypatch.setattr(run, "ALONE_SECONDS", 0 if processes > 1 else run.ALONE_SECONDS)
    fail = run._fail

    async def told(import_id, state, reason):
        if reason == "unexpected":
            print(repr(sys.exc_info()[1])[:3000], file=sys.stderr)
        await fail(import_id, state, reason)

    monkeypatch.setattr(run, "_fail", told)
    yield


async def upload(actor: Actor, workspace_id: str, data: bytes, **reading) -> dict:
    response = await actor.client.post(
        f"/workspaces/{workspace_id}/atlassian-imports",
        files={"file": ("backup.zip", data)},
        data=reading,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def act(actor: Actor, found: dict, verb: str, status: int = 200) -> dict:
    response = await actor.client.post(f"/atlassian-imports/{found['id']}/{verb}")
    assert response.status_code == status, response.text
    return response.json()


async def read(actor: Actor, found: dict) -> dict:
    response = await actor.client.get(f"/atlassian-imports/{found['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def choose(actor: Actor, found: dict, status: int = 200, **choices) -> dict:
    response = await actor.client.patch(f"/atlassian-imports/{found['id']}", json=choices)
    assert response.status_code == status, response.text
    return response.json()


async def analyzed(actor: Actor, workspace_id: str, data: bytes, **reading) -> dict:
    found = await upload(actor, workspace_id, data, **reading)
    await run_jobs()
    found = await read(actor, found)
    assert found["state"] == "analyzed", found["error"]
    return found


async def bring_in(actor: Actor, workspace_id: str, data: bytes, **choices) -> dict:
    """Upload, choose, confirm and run. ``choices``: as the API takes them, without the
    document of parity unless it is asked for."""
    found = await analyzed(actor, workspace_id, data)
    await choose(actor, found, **{"parity": False, **choices})
    await act(actor, found, "confirm")
    await run_jobs()
    found = await read(actor, found)
    assert found["state"] == "done", found["error"]
    return found


async def outcomes(actor: Actor, found: dict, **filters) -> dict[tuple[str, str], dict]:
    """The report, by kind and id in the source."""
    items, after = {}, None
    while True:
        response = await actor.client.get(
            f"/atlassian-imports/{found['id']}/report",
            params={**filters, "limit": 200, **({"after": after} if after else {})},
        )
        assert response.status_code == 200, response.text
        page = response.json()
        items |= {(item["kind"], item["source_id"]): item for item in page["items"]}
        after = page["next"]
        if after is None:
            return items


async def threads_of(actor: Actor, page_id: str, status: str = "open") -> list[dict]:
    """What is said on a page, each thread with its comments."""
    response = await actor.client.get(
        "/comment-threads",
        params={
            "target_type": "page",
            "target_id": page_id,
            "status": status,
            "limit": 100,
            "comments_limit": 100,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def pages_of(actor: Actor, workspace_id: str) -> dict[str, dict]:
    """The pages somebody finds as they open the trees of their projects, by id."""
    projects = (await actor.client.get(f"/workspaces/{workspace_id}/projects")).json()
    found, waiting = {}, [f"/projects/{project['id']}/pages" for project in projects]
    while waiting:
        response = await actor.client.get(waiting.pop())
        assert response.status_code == 200, response.text
        found |= {page["id"]: page for page in response.json()}
        waiting += [f"/pages/{page['id']}/children" for page in response.json()]
    return found


def place(found: dict, id: str) -> dict:
    return next(one for one in found["analysis"]["places"] if one["id"] == id)


def project_of(found: dict, id: str) -> uuid.UUID:
    return uuid.UUID(place(found, id)["target"]["project_id"])


async def id_of(db, found: dict, kind: str, source_id: str) -> str:
    """The id here of something of the source."""
    row = await db.get_one(AtlassianImport, uuid.UUID(found["id"]))
    return str(object_id(row.workspace_id, row.site, kind, source_id))


async def everything(db) -> dict[str, dict]:
    """All that imports left in the database, without what tells one run from another: two runs
    of the same backup are the same when this is."""
    members: dict[uuid.UUID, list[uuid.UUID]] = {}
    for audience_id, user_id in await db.execute(
        select(AudienceMember.audience_id, AudienceMember.user_id)
    ):
        members.setdefault(audience_id, []).append(user_id)
    owners = {one.id: one.page_owner_id for one in await db.scalars(select(Audience))}

    def kept(audience_id: uuid.UUID | None) -> Any:
        if audience_id is None:
            return None
        return owners[audience_id], sorted(members.get(audience_id, ()))

    there = select(AtlassianObject.target_id)

    async def rows(model: Any, *names: str, where: Any = None) -> dict:
        columns = [getattr(model, name) for name in names]
        query = select(model.id, *columns)
        if where is not None:
            query = query.where(where)
        return {row[0]: tuple(row[1:]) for row in await db.execute(query)}

    projects = Project.id.in_(there)
    pages = await rows(
        Page,
        *("project_id", "parent_id", "position", "title", "content_text", "content_json"),
        *("version", "level_rank", "created_by_id", "updated_by_id", "created_at", "updated_at"),
        *("origin", "audience_id"),
        where=Page.id.in_(there),
    )
    locked = set(await db.scalars(select(Page.id).where(Page.locked_at.is_not(None))))
    return {
        "pages": {id: (*row[:-1], id in locked, kept(row[-1])) for id, row in pages.items()},
        "revisions": await rows(
            PageRevision,
            *("page_id", "title", "page_version", "level_rank", "label", "created_by_id"),
            *("created_at", "origin"),
            where=PageRevision.page_id.in_(there),
        ),
        # A document has a random number of its own: what it says is the same.
        "texts": {
            id: document.derive(document.load(state))
            for model in (Page, PageRevision)
            for id, state in await db.execute(select(model.id, model.state))
            if id in pages or model is PageRevision
        },
        "lists": await rows(Database, "properties", "next_number", where=Database.id.in_(there)),
        "list_rows": await rows(
            DatabaseRow, "values", "position", "number", where=DatabaseRow.id.in_(there)
        ),
        "threads": await rows(
            CommentThread, "target_id", "anchored", "quote", "created_by_id", "resolved_at"
        ),
        "comments": await rows(Comment, "thread_id", "author_id", "body", "created_at", "origin"),
        "files": {
            id: (*row[:-1], kept(row[-1]))
            for id, row in (
                await rows(
                    Attachment,
                    *("project_id", "level_rank", "file_name", "sha256", "created_by_id"),
                    "audience_id",
                    where=Attachment.id.in_(there),
                )
            ).items()
        },
        "assets": await rows(ImportAsset, "page_id", "attachment_id", "origin"),
        "projects": await rows(
            Project, "name", "visibility", "home_page_id", "archived_at", where=projects
        ),
        "project members": {
            (row.project_id, row.user_id): row.role
            for row in await db.execute(
                select(ProjectMember.project_id, ProjectMember.user_id, ProjectMember.role).where(
                    ProjectMember.project_id.in_(there)
                )
            )
        },
        "awaited": {
            (row.email, row.project_id, row.role, row.audience_id is None): 1
            for row in await db.scalars(select(AtlassianReader))
        },
        "contributors": {
            (row.page_id, row.user_id): 1
            for row in await db.execute(
                select(PageContributor.page_id, PageContributor.user_id).where(
                    PageContributor.page_id.in_(there)
                )
            )
        },
        "objects": {
            (one.kind, one.source_id): one.target_id
            for one in await db.scalars(select(AtlassianObject))
            if one.kind != "audience"
        },
        "report": {
            (one.kind, one.source_id): (one.state, one.code, one.detail, one.place, one.target_id)
            for one in await db.scalars(select(AtlassianOutcome))
        },
    }
