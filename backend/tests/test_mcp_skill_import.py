"""Skills imported from a zip by an agent: ``import_skill_zip`` with the zip in base64, or an
upload link from ``create_upload_link`` that runs it. Always a draft for people to approve."""

import base64
import re
from urllib.parse import urlsplit

from httpx import AsyncClient
from sqlalchemy import select

from syna.audit.models import AuditEvent
from syna.db import SessionLocal
from syna.mcp import files as mcp_files
from syna.mcp.router import ImportedSkill
from syna.skills import importing

from .conftest import Api, World
from .mcp_support import call, connect, http_client, ok
from .test_mcp import token
from .test_skill_import import SKILL_MD, make_zip, skill_zip
from .test_skills import approve, create, propose, save, see_all


def _path(url: str) -> str:
    return urlsplit(url).path.removeprefix("/api/v1")


def encoded(data: bytes) -> str:
    return base64.b64encode(data).decode()


async def test_an_agent_imports_a_zip_only_as_a_draft(api: Api, world: World) -> None:
    admin_token = await token(api, world.admin)
    async with connect(admin_token) as client:
        result = await ok(
            client,
            "import_skill_zip",
            project_id=world.general,
            content_base64=encoded(make_zip(skill_zip(), folder="release-notes/")),
        )
        assert result.data["created"] is True
        assert re.fullmatch(r"release-notes-[0-9a-f]{6}", result.data["slug"])
        assert result.data["files"] == ["scripts/check.py"]
        assert "It is a draft" in result.text
        # Not approved: no agent receives it.
        unserved = await call(client, "get_skill", name=result.data["slug"])
        assert unserved.error["code"] == "skill.not_found"

    skill = (await world.admin.client.get(f"/skills/{result.data['skill_id']}")).json()
    assert skill["open_proposal"] is None
    assert skill["published_number"] is None
    async with SessionLocal() as session:
        audited = await session.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "mcp.write", AuditEvent.target_id == skill["id"]
            )
        )
    assert audited is not None
    assert audited.details["tool"] == "import_skill_zip"

    # The token cannot put it up for approval either: a person proposes, at a browser.
    async with http_client(admin_token) as http:
        proposed = await http.post(f"/api/v1/skills/{skill['id']}/propose", json={})
    assert (proposed.status_code, proposed.json()["code"]) == (403, "auth.session_required")

    # Someone else proposes it: the person whose token imported it is still its author.
    version = await propose(world.editor, skill)
    await see_all(world.admin, version)
    refused = await approve(world.admin, version)
    assert (refused.status_code, refused.json()["code"]) == (403, "skill.author_cannot_approve")
    await see_all(world.owner, version)
    assert (await approve(world.owner, version)).status_code == 200

    # Nor propose an approved version again.
    async with http_client(admin_token) as http:
        rolled = await http.post(
            f"/api/v1/skills/{skill['id']}/rollback", json={"version_id": version["id"]}
        )
    assert (rolled.status_code, rolled.json()["code"]) == (403, "auth.session_required")
    after = (await world.admin.client.get(f"/skills/{skill['id']}")).json()
    assert after["open_proposal"] is None


async def test_a_zip_replaces_the_draft_of_a_skill_an_agent_can_edit(
    api: Api, world: World
) -> None:
    skill = await create(world.editor, world.general)
    data = make_zip(
        {"SKILL.md": SKILL_MD, "references/tone.md": "Friendly."}, folder="release-notes/"
    )
    async with connect(await token(api, world.editor)) as client:
        result = await ok(
            client, "import_skill_zip", skill_id=skill["id"], content_base64=encoded(data)
        )
    assert result.data["created"] is False
    assert (result.data["skill_id"], result.data["slug"]) == (skill["id"], skill["slug"])
    assert result.data["draft_revision"] == skill["draft_revision"] + 1
    assert result.data["files"] == ["references/tone.md"]

    async with connect(await token(api, world.viewer)) as client:
        hidden = await call(
            client, "import_skill_zip", skill_id=skill["id"], content_base64=encoded(data)
        )
        assert hidden.error["code"] == "skill.not_found"
        project = await call(
            client, "import_skill_zip", project_id=world.general, content_base64=encoded(data)
        )
        assert project.is_error
    async with connect(await token(api, world.outsider)) as client:
        away = await call(
            client, "import_skill_zip", project_id=world.general, content_base64=encoded(data)
        )
        assert away.error["code"] == "project.not_found"
    after = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert after["draft_revision"] == result.data["draft_revision"]


async def test_a_refused_zip_lists_every_problem_to_the_agent(api: Api, world: World) -> None:
    data = make_zip(
        skill_zip(**{"../escape.md": "x", "image.md": b"\xff\xfe\x00", "nested.zip": b"PK\x03\x04"})
    )
    async with connect(await token(api, world.editor)) as client:
        refused = await call(
            client, "import_skill_zip", project_id=world.general, content_base64=encoded(data)
        )
        forged = await call(
            client, "import_skill_zip", project_id=world.general, staged_upload="syna-upload:x"
        )
    error = refused.error
    assert error["code"] == "skill.import_invalid"
    listed = {(problem["code"], problem["path"]) for problem in error["params"]["errors"]}
    assert listed == {
        ("skill.archive_path_unsafe", "../escape.md"),
        ("skill.file_type_not_allowed", "image.md"),
        ("skill.file_type_not_allowed", "nested.zip"),
    }
    for code, path in listed:
        assert f"{code} ({path})" in error["message"]
    assert forged.error["code"] == "upload_link.invalid"
    assert (await world.editor.client.get(f"/projects/{world.general}/skills")).json() == []


async def test_a_skill_zip_sent_to_an_upload_link(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    skill = await create(world.editor, world.general)
    async with connect(await token(api, world.editor)) as client:
        new = await ok(
            client,
            "create_upload_link",
            new_skill_project_id=world.general,
            filename="release-notes.zip",
        )
        draft = await ok(
            client, "create_upload_link", skill_id=skill["id"], filename="release-notes.zip"
        )
        broken = await ok(client, "create_upload_link", skill_id=skill["id"], filename="broken.zip")
        both = await call(
            client,
            "create_upload_link",
            skill_id=skill["id"],
            new_skill_project_id=world.general,
            filename="x.zip",
        )
        assert both.error["code"] == "request.invalid"
        for_page = await call(
            client, "create_upload_link", skill_id=skill["id"], level_rank=10, filename="x.zip"
        )
        assert for_page.error["code"] == "request.invalid"
    async with connect(await token(api, world.viewer)) as client:
        viewer = await call(client, "create_upload_link", skill_id=skill["id"], filename="x.zip")
        assert viewer.error["code"] == "skill.not_found"

    data = make_zip(skill_zip(), folder="release-notes/")
    created = await anonymous.put(_path(new.data["upload_url"]), content=data)
    assert created.status_code == 200, created.text
    imported = ImportedSkill.model_validate(created.json())
    assert imported.created is True
    assert re.fullmatch(r"release-notes-[0-9a-f]{6}", imported.slug)
    again = await anonymous.put(_path(new.data["upload_url"]), content=data)
    assert (again.status_code, again.json()["code"]) == (409, "upload_link.used")

    replaced = await anonymous.put(
        _path(draft.data["upload_url"]),
        content=make_zip({"SKILL.md": SKILL_MD, "references/tone.md": "Friendly."}),
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["skill_id"] == skill["id"]
    assert replaced.json()["created"] is False
    files = (await world.editor.client.get(f"/skills/{skill['id']}")).json()["files"]
    assert [f["path"] for f in files] == ["references/tone.md"]

    refused = await anonymous.put(_path(broken.data["upload_url"]), content=b"not a zip")
    assert (refused.status_code, refused.json()["code"]) == (422, "skill.import_invalid")
    assert [p["code"] for p in refused.json()["params"]["errors"]] == ["skill.archive_invalid"]
    too_large = await anonymous.put(
        _path(broken.data["upload_url"]), content=b"PK" + b"0" * importing.MAX_ARCHIVE_BYTES
    )
    assert (too_large.status_code, too_large.json()["code"]) == (413, "skill.archive_too_large")


async def test_an_upload_link_keeps_the_draft_and_level_it_was_made_for(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    skill = await create(world.editor, world.general)
    async with connect(await token(api, world.owner)) as client:
        draft = await ok(client, "create_upload_link", skill_id=skill["id"], filename="a.zip")
        new = await ok(
            client, "create_upload_link", new_skill_project_id=world.general, filename="b.zip"
        )
    # A person saves the draft after the link was made: the zip does not overwrite it.
    saved = await save(world.editor, skill, body="Saved meanwhile.")
    assert saved.status_code == 200, saved.text
    late = await anonymous.put(_path(draft.data["upload_url"]), content=make_zip(skill_zip()))
    assert (late.status_code, late.json()["code"]) == (409, "skill.draft_conflict")
    after = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert after["body"] == "Saved meanwhile."

    # The project became less confidential after the link was made: the new skill is not.
    lowered = await world.owner.client.patch(
        f"/projects/{world.general}", json={"default_level_rank": 0}
    )
    assert lowered.status_code == 200, lowered.text
    created = await anonymous.put(_path(new.data["upload_url"]), content=make_zip(skill_zip()))
    assert created.status_code == 200, created.text
    imported = (await world.owner.client.get(f"/skills/{created.json()['skill_id']}")).json()
    assert imported["level_rank"] == 10
    hidden = await world.viewer.client.get(f"/skills/{imported['id']}")
    assert hidden.status_code == 404


async def test_a_skill_link_without_its_draft_or_level_is_refused(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    # Links signed before they named the draft revision or the level: asked for again.
    skill = await create(world.editor, world.general)
    principal_token = await token(api, world.editor)
    async with connect(principal_token) as client:
        links = [
            await ok(client, "create_upload_link", skill_id=skill["id"], filename="a.zip"),
            await ok(
                client, "create_upload_link", new_skill_project_id=world.general, filename="b.zip"
            ),
        ]
    for link, claim in zip(links, ("r", "l"), strict=True):
        payload = mcp_files.read_link(_path(link.data["upload_url"]).rsplit("/", 1)[-1])
        assert payload is not None
        del payload[claim]
        legacy = mcp_files.sign_link(payload)
        refused = await anonymous.put(f"/mcp/uploads/{legacy}", content=make_zip(skill_zip()))
        assert (refused.status_code, refused.json()["code"]) == (404, "upload_link.invalid")
    listed = (await world.editor.client.get(f"/projects/{world.general}/skills")).json()
    assert [s["id"] for s in listed] == [skill["id"]]
    after = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert after["draft_revision"] == skill["draft_revision"]


async def test_a_new_skill_link_takes_a_default_level_raised_since(
    api: Api, world: World, anonymous: AsyncClient
) -> None:
    async with connect(await token(api, world.owner)) as client:
        link = await ok(
            client, "create_upload_link", new_skill_project_id=world.general, filename="a.zip"
        )
    raised = await world.owner.client.patch(
        f"/projects/{world.general}", json={"default_level_rank": 20}
    )
    assert raised.status_code == 200, raised.text
    created = await anonymous.put(_path(link.data["upload_url"]), content=make_zip(skill_zip()))
    assert created.status_code == 200, created.text
    imported = (await world.owner.client.get(f"/skills/{created.json()['skill_id']}")).json()
    assert imported["level_rank"] == 20
