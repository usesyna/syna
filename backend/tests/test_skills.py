"""Skills over REST: drafts, limits, access, the four-eyes review, versions, suspension,
trash, duplicates, usage and the activity."""

import asyncio
import re
import uuid

import pytest
from sqlalchemy import create_engine, delete, event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import NullPool

from syna import events
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.extensions import registry
from syna.permissions import Principal
from syna.skills import content, service
from syna.skills.models import Skill, SkillReviewComment, SkillUsage, SkillVersion, SkillVersionFile
from syna.workspaces.models import Project, Role, WorkspaceMember

from .conftest import Actor, Api, World, wait_until_blocked
from .test_two_step_domains import require_two_step

SCRIPT = """#!/usr/bin/env python3
import subprocess
import requests

def main():
    data = requests.get("https://api.example.com/releases").json()
    with open("notes.md", "w") as out:
        out.write(str(data))
    subprocess.run(["git", "log"])
"""

BODY = "Write the release notes. Run `scripts/check.py` first.\n"


async def create(actor: Actor, project_id: str, name: str = "Release notes", **fields) -> dict:
    payload = {
        "name": name,
        "description": "Use it when writing release notes for a client.",
        "body": BODY,
        "files": [{"path": "scripts/check.py", "content": SCRIPT}],
        **fields,
    }
    response = await actor.client.post(f"/projects/{project_id}/skills", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def save(actor: Actor, skill: dict, **fields):
    current = (await actor.client.get(f"/skills/{skill['id']}")).json()
    return await actor.client.patch(
        f"/skills/{skill['id']}", json={"expected_revision": current["draft_revision"], **fields}
    )


async def propose(actor: Actor, skill: dict, **fields) -> dict:
    response = await actor.client.post(f"/skills/{skill['id']}/propose", json=fields)
    assert response.status_code == 200, response.text
    return response.json()


async def review(actor: Actor, version: dict) -> dict:
    response = await actor.client.get(f"/skill-versions/{version['id']}/review")
    assert response.status_code == 200, response.text
    return response.json()


async def see_all(actor: Actor, version: dict) -> dict:
    current = await review(actor, version)
    for file in current["files"]:
        response = await actor.client.put(
            f"/skill-versions/{version['id']}/seen",
            json={
                "path": file["path"],
                "sha256": file["sha256"],
                "old_sha256": file["old_sha256"],
            },
        )
        assert response.status_code == 200, response.text
        current = response.json()
    return current


async def approve(actor: Actor, version: dict, content_hash: str | None = None):
    return await actor.client.post(
        f"/skill-versions/{version['id']}/approve",
        json={"content_hash": content_hash or version["content_hash"]},
    )


async def publish(author: Actor, approver: Actor, skill: dict) -> dict:
    version = await propose(author, skill)
    await see_all(approver, version)
    response = await approve(approver, version)
    assert response.status_code == 200, response.text
    return response.json()


# --- Drafts -------------------------------------------------------------------


async def test_create_and_autosave_a_draft(world: World) -> None:
    skill = await create(world.editor, world.general)
    # The editor does not read every level: the agent name carries a random suffix.
    assert re.fullmatch(r"release-notes-[0-9a-f]{6}", skill["slug"])
    assert skill["level_rank"] == 10
    assert skill["published_number"] is None
    assert skill["has_unproposed_changes"] is True
    assert [file["path"] for file in skill["files"]] == ["scripts/check.py"]
    assert skill["files"][0]["script"] is True
    # Compared with nothing yet: every file is new, the script first.
    assert [(c["path"], c["status"]) for c in skill["file_changes"]] == [
        ("scripts/check.py", "added"),
        ("SKILL.md", "added"),
    ]
    kinds = {hint["kind"] for hint in skill["file_changes"][0]["hints"]}
    assert kinds == {"files", "network", "programs"}
    assert skill["issues"] == []

    saved = await save(
        world.editor,
        skill,
        body="No mention of the script.",
        put_files=[{"path": "references/tone.md", "content": "Friendly."}],
    )
    assert saved.status_code == 200, saved.text
    draft = saved.json()
    assert draft["draft_revision"] == skill["draft_revision"] + 1
    assert {f["path"] for f in draft["files"]} == {"scripts/check.py", "references/tone.md"}
    assert draft["issues"] == [
        {"code": "script.not_mentioned", "severity": "warning", "path": "scripts/check.py"}
    ]

    # A save from a stale revision is refused, so two tabs never overwrite each other.
    stale = await world.editor.client.patch(
        f"/skills/{skill['id']}", json={"expected_revision": skill["draft_revision"], "body": "x"}
    )
    assert (stale.status_code, stale.json()["code"]) == (409, "skill.draft_conflict")

    deleted = await save(world.editor, skill, delete_paths=["references/tone.md"])
    assert [f["path"] for f in deleted.json()["files"]] == ["scripts/check.py"]

    # A viewer reads but does not write; a second skill cannot take the same agent name.
    hidden = await world.viewer.client.patch(
        f"/skills/{skill['id']}", json={"expected_revision": 0, "body": "x"}
    )
    assert (hidden.status_code, hidden.json()["code"]) == (404, "skill.not_found")
    plain = await create(world.owner, world.general)
    assert plain["slug"] == "release-notes"
    taken = await world.owner.client.post(
        f"/projects/{world.general}/skills", json={"name": "Release notes"}
    )
    assert (taken.status_code, taken.json()["code"]) == (409, "skill.slug_taken")


async def test_taken_agent_names_tell_nothing_about_skills_out_of_reach(world: World) -> None:
    # The owner reads every level: their names are plain, and a taken one is said to be.
    hidden = await create(world.owner, world.general, "Merger plan", level_rank=30)
    assert hidden["slug"] == "merger-plan"

    # The admin reads up to level 20: the same name is no conflict for them, it is suffixed
    # whatever the project holds, and they cannot ask for a name to probe the project.
    mine = await create(world.admin, world.general, "Merger plan")
    assert re.fullmatch(r"merger-plan-[0-9a-f]{6}", mine["slug"])
    for payload in ({"name": "Probe", "slug": "merger-plan"}, {"name": "Probe", "slug": "free"}):
        asked = await world.admin.client.post(f"/projects/{world.general}/skills", json=payload)
        assert (asked.status_code, asked.json()["code"]) == (403, "skill.slug_choice_not_allowed")
    renamed = await save(world.admin, mine, slug="merger-plan")
    assert (renamed.status_code, renamed.json()["code"]) == (403, "skill.slug_choice_not_allowed")
    copied = await world.admin.client.post(
        f"/skills/{mine['id']}/duplicate", json={"project_id": world.general, "slug": "x"}
    )
    assert (copied.status_code, copied.json()["code"]) == (403, "skill.slug_choice_not_allowed")


async def test_every_save_of_the_draft_can_be_read_back(world: World) -> None:
    skill = await create(world.editor, world.general)
    await save(world.editor, skill, body="First save.")
    await save(
        world.admin,
        skill,
        body="Second save.",
        put_files=[{"path": "references/tone.md", "content": "Friendly."}],
        delete_paths=["scripts/check.py"],
    )
    url = f"/skills/{skill['id']}/draft-revisions"
    listed = (await world.editor.client.get(url)).json()
    assert [(item["revision"], item["editor"]["user_id"]) for item in listed] == [
        (2, str(world.admin.id)),
        (1, str(world.editor.id)),
        (0, str(world.editor.id)),
    ]
    first = (await world.editor.client.get(f"{url}/1")).json()
    assert (first["body"], [f["path"] for f in first["files"]]) == (
        "First save.",
        ["scripts/check.py"],
    )
    assert first["files"][0]["content"] == SCRIPT
    created = (await world.editor.client.get(f"{url}/0")).json()
    assert created["body"] == BODY
    latest = (await world.editor.client.get(f"{url}/2")).json()
    assert (latest["body"], [f["path"] for f in latest["files"]]) == (
        "Second save.",
        ["references/tone.md"],
    )
    missing = await world.editor.client.get(f"{url}/9")
    assert (missing.status_code, missing.json()["code"]) == (404, "skill.draft_revision_not_found")
    hidden = await world.viewer.client.get(f"{url}/1")
    assert (hidden.status_code, hidden.json()["code"]) == (404, "skill.not_found")


async def test_a_save_that_edits_a_file_keeps_both_contents(world: World) -> None:
    skill = await create(world.editor, world.general)
    edited = SCRIPT + "# second\n"
    saved = await save(
        world.editor, skill, put_files=[{"path": "scripts/check.py", "content": edited}]
    )
    assert saved.status_code == 200, saved.text
    url = f"/skills/{skill['id']}/draft-revisions"
    before = (await world.editor.client.get(f"{url}/0")).json()
    after = (await world.editor.client.get(f"{url}/1")).json()
    assert [f["content"] for f in before["files"]] == [SCRIPT]
    assert [f["content"] for f in after["files"]] == [edited]


@pytest.mark.parametrize(
    ("files", "status", "code"),
    [
        ([{"path": "bundle.zip", "content": "PK"}], 422, "skill.file_type_not_allowed"),
        ([{"path": "../escape.py", "content": "x"}], 422, "skill.file_path_invalid"),
        ([{"path": "SKILL.md", "content": "x"}], 422, "skill.file_path_invalid"),
        ([{"path": "bin.dat", "content": "a\u0000b"}], 422, "skill.file_type_not_allowed"),
        (
            [{"path": f"ref/{n}.md", "content": "x" * 90_000} for n in range(25)],
            413,
            "skill.too_large",
        ),
    ],
)
async def test_files_out_of_the_limits_are_refused(
    world: World, files: list, status: int, code: str
) -> None:
    response = await world.editor.client.post(
        f"/projects/{world.general}/skills", json={"name": "Limits", "files": files}
    )
    assert (response.status_code, response.json()["code"]) == (status, code)
    skill = await create(world.editor, world.general)
    saved = await save(world.editor, skill, put_files=files)
    assert (saved.status_code, saved.json()["code"]) == (status, code)


async def test_nul_characters_are_refused_as_invalid_input(world: World) -> None:
    for field in ("name", "description", "body", "slug"):
        response = await world.editor.client.post(
            f"/projects/{world.general}/skills", json={"name": "Nul", field: "a\u0000b"}
        )
        assert response.status_code == 422, field
    skill = await create(world.editor, world.general)
    assert (await save(world.editor, skill, body="a\u0000b")).status_code == 422
    assert (await save(world.editor, skill, delete_paths=["a\u0000b"])).status_code == 422
    noted = await world.editor.client.post(
        f"/skills/{skill['id']}/propose", json={"note": "a\u0000b"}
    )
    assert noted.status_code == 422
    version = await propose(world.editor, skill)
    comment = await world.admin.client.post(
        f"/skill-versions/{version['id']}/comments",
        json={"revision": 1, "path": "SKILL.md", "body": "a\u0000b"},
    )
    assert comment.status_code == 422
    usage = await world.editor.client.post(
        f"/skills/{skill['id']}/usage",
        json={"client": "claude_code", "installation_id": "a\u0000b", "content_hash": "a" * 64},
    )
    assert usage.status_code == 422
    searched = await world.editor.client.get(
        f"/projects/{world.general}/skills", params={"q": "a\u0000b"}
    )
    assert searched.status_code == 422


async def test_a_project_holds_at_most_a_hundred_skills(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(content, "MAX_SKILLS_PER_PROJECT", 2)
    first = await create(world.editor, world.general, "One")
    await create(world.editor, world.general, "Two")
    full = await world.editor.client.post(f"/projects/{world.general}/skills", json={"name": "3"})
    assert (full.status_code, full.json()["code"]) == (409, "skill.limit_reached")
    assert (await world.editor.client.post(f"/skills/{first['id']}/trash")).status_code == 200
    third = await create(world.editor, world.general, "Three")
    # Restoring the first one would make three.
    restored = await world.editor.client.post(f"/skills/{first['id']}/restore")
    assert (restored.status_code, restored.json()["code"]) == (409, "skill.limit_reached")
    await world.editor.client.post(f"/skills/{third['id']}/trash")
    assert (await world.editor.client.post(f"/skills/{first['id']}/restore")).status_code == 200


# --- Access -------------------------------------------------------------------


async def test_whoever_cannot_read_the_project_or_level_gets_the_neutral_answer(
    api: Api, world: World
) -> None:
    skill = await create(world.editor, world.general)
    version = await propose(world.editor, skill)
    secret = await create(world.owner, world.secret, "Secret skill")
    restricted = await create(world.admin, world.general, "Restricted", level_rank=20)
    missing = str(uuid.uuid4())

    for actor, skill_id in (
        (world.outsider, skill["id"]),
        (world.viewer, skill["id"]),  # clearance 0, the skill is at 10
        (world.editor, secret["id"]),
        (world.editor, restricted["id"]),
        (world.editor, missing),
    ):
        for url in (
            f"/skills/{skill_id}",
            f"/skills/{skill_id}/versions",
            f"/skills/{skill_id}/usage",
            f"/skills/{skill_id}/activity",
        ):
            response = await actor.client.get(url)
            assert (response.status_code, response.json()["code"]) == (404, "skill.not_found")
    for actor in (world.outsider, world.viewer):
        response = await actor.client.get(f"/skill-versions/{version['id']}/review")
        assert (response.status_code, response.json()["code"]) == (404, "skill.version_not_found")

    listed = (await world.editor.client.get(f"/projects/{world.general}/skills")).json()
    assert [item["id"] for item in listed] == [skill["id"]]
    assert (await world.viewer.client.get(f"/projects/{world.general}/skills")).json() == []
    found = await world.editor.client.get(
        f"/projects/{world.general}/skills", params={"q": "client"}
    )
    assert [item["id"] for item in found.json()] == [skill["id"]]
    none = await world.editor.client.get(f"/projects/{world.general}/skills", params={"q": "zzz"})
    assert none.json() == []

    # Below the default level of the project is refused, above the clearance too.
    low = await world.editor.client.post(
        f"/projects/{world.general}/skills", json={"name": "Low", "level_rank": 0}
    )
    assert (low.status_code, low.json()["code"]) == (409, "skill.level_below_project")
    high = await world.editor.client.post(
        f"/projects/{world.general}/skills", json={"name": "High", "level_rank": 20}
    )
    assert (high.status_code, high.json()["code"]) == (403, "permission.level_above_clearance")

    # The workspace audit log shows an admin only the skills they can read.
    confidential = await create(world.owner, world.general, "Confidential", level_rank=30)
    events = await api.audit(world.admin, world.acme, action="skill.create")
    assert {event["target_id"] for event in events} == {skill["id"], secret["id"], restricted["id"]}
    events = await api.audit(world.owner, world.acme, action="skill.create")
    assert confidential["id"] in {event["target_id"] for event in events}
    assert all("name" not in event["metadata"] for event in events)


async def test_an_agent_name_is_never_a_windows_device_name(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Derived from the name, a device name gets a suffix; chosen, it is refused.
    skill = await create(world.owner, world.general, "Con")
    assert skill["slug"] == "con-skill"
    chosen = await world.owner.client.post(
        f"/projects/{world.general}/skills", json={"name": "Printer", "slug": "prn"}
    )
    assert (chosen.status_code, chosen.json()["code"]) == (422, "skill.slug_unportable")

    # A skill named so before the rule is never published: its proposal is refused...
    await db.execute(update(Skill).where(Skill.id == uuid.UUID(skill["id"])).values(slug="con"))
    await db.commit()
    read = (await world.owner.client.get(f"/skills/{skill['id']}")).json()
    assert {"code": "slug.unportable", "severity": "error", "path": None} in read["issues"]
    refused = await world.owner.client.post(f"/skills/{skill['id']}/propose", json={})
    assert (refused.status_code, refused.json()["code"]) == (422, "skill.invalid")

    # ...and so is the approval of one proposed before it.
    with monkeypatch.context() as patched:
        patched.setattr(content, "validate", lambda snapshot: [])
        version = await propose(world.owner, skill)
    await see_all(world.admin, version)
    approval = await approve(world.admin, version)
    assert (approval.status_code, approval.json()["code"]) == (409, "skill.slug_unportable")

    # A copy takes a portable name, and is approved like any other.
    copied = await world.owner.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.general}
    )
    assert copied.status_code == 200, copied.text
    assert copied.json()["skill"]["slug"] == "con-skill"


# --- Review and approval --------------------------------------------------------


async def test_four_eyes_approval_bound_to_the_seen_content(api: Api, world: World) -> None:
    skill = await create(world.editor, world.general)

    # An incomplete draft cannot be proposed.
    await save(world.editor, skill, description="")
    invalid = await world.editor.client.post(f"/skills/{skill['id']}/propose", json={})
    assert (invalid.status_code, invalid.json()["code"]) == (422, "skill.invalid")
    assert invalid.json()["params"]["issues"] == [
        {"code": "description.missing", "severity": "error", "path": None}
    ]
    await save(world.editor, skill, description="Use it when writing release notes.")

    reviewer = await world.editor.client.post(
        f"/skills/{skill['id']}/propose", json={"reviewer_id": str(world.editor.id)}
    )
    assert (reviewer.status_code, reviewer.json()["code"]) == (422, "skill.reviewer_not_eligible")
    version = await propose(
        world.editor, skill, note="First version", reviewer_id=str(world.admin.id)
    )
    assert (version["number"], version["state"], version["revision"]) == (1, "in_review", 1)
    assert version["reviewer"]["user_id"] == str(world.admin.id)
    assert version["skill_md"].startswith('---\nname: "release-notes-')
    again = await world.editor.client.post(f"/skills/{skill['id']}/propose", json={})
    assert (again.status_code, again.json()["code"]) == (409, "skill.no_changes")

    # The author sees why they cannot approve; an editor is not an admin.
    mine = await review(world.editor, version)
    assert mine["can_approve"] is False
    assert "not_admin" in mine["blockers"]
    assert "author" not in mine["blockers"]
    assert mine["is_author"] is True
    assert (await approve(world.editor, version)).status_code == 403

    # The admin must see every changed file, scripts first.
    theirs = await review(world.admin, version)
    assert [file["path"] for file in theirs["files"]] == ["scripts/check.py", "SKILL.md"]
    assert theirs["blockers"] == ["unseen_files"]
    assert {person["user_id"] for person in theirs["eligible_reviewers"]} == {
        str(world.owner.id),
        str(world.admin.id),
    }
    unseen = await approve(world.admin, version)
    assert (unseen.status_code, unseen.json()["code"]) == (409, "skill.unseen_files")
    assert unseen.json()["params"]["paths"] == ["scripts/check.py", "SKILL.md"]
    stale_mark = await world.admin.client.put(
        f"/skill-versions/{version['id']}/seen",
        json={"path": "SKILL.md", "sha256": "0" * 64, "old_sha256": None},
    )
    assert (stale_mark.status_code, stale_mark.json()["code"]) == (409, "skill.content_changed")
    seen = await see_all(world.admin, version)
    assert seen["can_approve"] is True
    assert seen["unseen"] == []

    # A token never approves, nor marks a file as seen for the person, and the approval
    # names the content it was shown.
    token, _ = await api.token(world.admin)
    marked = await token.put(
        f"/skill-versions/{version['id']}/seen",
        json={"path": "SKILL.md", "sha256": seen["files"][1]["sha256"], "old_sha256": None},
    )
    assert (marked.status_code, marked.json()["code"]) == (403, "auth.session_required")
    by_token = await token.post(
        f"/skill-versions/{version['id']}/approve", json={"content_hash": version["content_hash"]}
    )
    assert (by_token.status_code, by_token.json()["code"]) == (403, "auth.session_required")
    wrong = await approve(world.admin, version, "f" * 64)
    assert (wrong.status_code, wrong.json()["code"]) == (409, "skill.content_changed")

    approved = await approve(world.admin, version)
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved"
    assert approved.json()["approved_hash"] == version["content_hash"]
    assert approved.json()["published"] is True
    out = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert (out["published_number"], out["has_unproposed_changes"]) == (1, False)
    assert all(change["status"] == "unchanged" for change in out["file_changes"])
    # The agent name is fixed once a version is approved.
    locked = await save(world.editor, skill, slug="other-name")
    assert (locked.status_code, locked.json()["code"]) == (409, "skill.slug_locked")


async def test_a_revision_voids_the_marks_of_what_it_changes(world: World) -> None:
    skill = await create(world.editor, world.general)
    await publish(world.editor, world.admin, skill)

    await save(
        world.editor,
        skill,
        body=BODY + "Keep it short.\n",
        put_files=[{"path": "scripts/check.py", "content": SCRIPT + "print('done')\n"}],
    )
    version = await propose(world.editor, skill)
    assert (version["number"], version["base_number"]) == (2, 1)
    current = await review(world.admin, version)
    assert [(f["path"], f["status"]) for f in current["files"]] == [
        ("scripts/check.py", "modified"),
        ("SKILL.md", "modified"),
    ]
    assert current["files"][0]["diff"].startswith("--- a/scripts/check.py\n+++ b/scripts/check.py")
    assert current["files"][0]["added"] == 1
    await see_all(world.admin, version)

    # The author revises the script: the mark on it no longer counts, the other one does.
    await save(
        world.editor,
        skill,
        put_files=[{"path": "scripts/check.py", "content": SCRIPT + "print('ok')\n"}],
    )
    revised = await propose(world.editor, skill)
    assert (revised["id"], revised["number"], revised["revision"]) == (version["id"], 2, 2)
    assert revised["content_hash"] != version["content_hash"]
    stale = await approve(world.admin, version)
    assert (stale.status_code, stale.json()["code"]) == (409, "skill.content_changed")
    after = await review(world.admin, revised)
    assert after["unseen"] == ["scripts/check.py"]
    unseen = await approve(world.admin, revised)
    assert unseen.json()["params"]["paths"] == ["scripts/check.py"]
    await see_all(world.admin, revised)
    assert (await approve(world.admin, revised)).status_code == 200


async def test_an_admin_who_wrote_a_version_approves_it_and_an_editor_never_does(
    world: World,
) -> None:
    skill = await create(world.editor, world.general)
    # The admin edits the draft before the editor proposes it: the admin is an author too.
    await save(world.admin, skill, body=BODY + "One more step.\n")
    version = await propose(world.editor, skill)
    assert set(version["author_ids"]) == {str(world.editor.id), str(world.admin.id)}
    # The editor wrote it and is no admin: never theirs to decide.
    refused = await approve(world.editor, version)
    assert refused.status_code in (403, 404)
    seen = await review(world.editor, version)
    assert "not_admin" in seen["blockers"]
    # An admin among the authors is listed and decides once every file is seen.
    seen = await review(world.admin, version)
    assert str(world.admin.id) in {person["user_id"] for person in seen["eligible_reviewers"]}
    assert "needs_another_admin" not in seen
    assert set(seen["blockers"]) == {"unseen_files"}
    early = await approve(world.admin, version)
    assert (early.status_code, early.json()["code"]) == (409, "skill.unseen_files")
    seen = await see_all(world.admin, version)
    assert seen["blockers"] == []
    assert seen["can_approve"] is True
    assert (await approve(world.admin, version)).status_code == 200

    # The admin may also be asked as the reviewer of what they wrote.
    await save(world.admin, skill, body=BODY + "Two more steps.\n")
    revised = await propose(world.admin, skill, reviewer_id=str(world.admin.id))
    # A revision by the reviewer keeps them as the reviewer: they can still approve it.
    await save(world.admin, skill, body=BODY + "Three more steps.\n")
    revised = await propose(world.admin, skill)
    assert revised["reviewer"]["user_id"] == str(world.admin.id)
    await see_all(world.admin, revised)
    assert (await approve(world.admin, revised)).status_code == 200


async def test_the_approval_note_reaches_the_authors(world: World) -> None:
    received: list[events.Event] = []

    async def handler(session, event: events.Event) -> None:
        received.append(event)

    skill = await create(world.editor, world.general)
    version = await propose(world.editor, skill)
    await see_all(world.admin, version)
    events.subscribe(handler, actions=["skill.approve"])
    try:
        approved = await world.admin.client.post(
            f"/skill-versions/{version['id']}/approve",
            json={"content_hash": version["content_hash"], "note": "Thanks, ship it."},
        )
    finally:
        events.unsubscribe(handler)
    assert approved.status_code == 200, approved.text
    # As a change request does, the approval tells the authors what the reviewer wrote.
    assert [event.payload for event in received] == [{"note": "Thanks, ship it."}]
    history = (await world.editor.client.get(f"/skills/{skill['id']}/versions")).json()
    assert history[0]["decision_note"] == "Thanks, ship it."


async def test_who_wrote_the_content_approves_it_back_as_an_admin(world: World) -> None:
    skill = await create(world.admin, world.general)
    first = await publish(world.admin, world.owner, skill)
    await save(world.editor, skill, body=BODY + "Two.\n")
    await publish(world.editor, world.owner, skill)

    # The admin wrote the first version and approves bringing it back.
    rolled = await world.editor.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": first["id"]}
    )
    assert set(rolled.json()["author_ids"]) == {str(world.admin.id), str(world.editor.id)}
    await see_all(world.admin, rolled.json())
    assert (await approve(world.admin, rolled.json())).status_code == 200

    # A copy keeps who wrote the original as authors, and an admin among them approves it.
    copied = await world.editor.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.general}
    )
    copy = copied.json()["skill"]
    proposal = await propose(world.editor, copy)
    assert str(world.admin.id) in proposal["author_ids"]
    await see_all(world.admin, proposal)
    assert (await approve(world.admin, proposal)).status_code == 200


async def test_a_suspended_version_comes_back_only_through_a_new_approval(
    world: World,
) -> None:
    skill = await create(world.admin, world.general)
    await publish(world.admin, world.owner, skill)
    assert (await world.owner.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200

    # The editor proposes the same content again: the admin who wrote it reviews it in full.
    again = await propose(world.editor, skill)
    assert set(again["author_ids"]) == {str(world.admin.id), str(world.editor.id)}
    # Clients receive nothing now: every file is reviewed again, not an empty diff.
    assert again["base_number"] is None
    seen = await see_all(world.admin, again)
    assert seen["blockers"] == []
    assert [file["status"] for file in seen["files"]] == ["added", "added"]
    await world.editor.client.post(f"/skill-versions/{again['id']}/withdraw")

    # Brought back by a rollback, the same: it needs an approval, which its author may give.
    first = (await world.editor.client.get(f"/skills/{skill['id']}/versions")).json()[-1]
    rolled = await world.editor.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": first["id"]}
    )
    assert str(world.admin.id) in rolled.json()["author_ids"]
    assert (await approve(world.editor, rolled.json())).status_code in (403, 404)
    await see_all(world.admin, rolled.json())
    assert (await approve(world.admin, rolled.json())).status_code == 200


async def test_a_proposal_open_when_its_base_is_suspended_is_reviewed_in_full(
    api: Api, world: World
) -> None:
    async def proposed_over_published(project_id: str, name: str) -> tuple[dict, dict]:
        skill = await create(world.editor, project_id, name)
        await publish(world.editor, world.admin, skill)
        await save(world.editor, skill, body=BODY + "Only the instructions change.\n")
        version = await propose(world.editor, skill)
        seen = await see_all(world.admin, version)
        assert [file["path"] for file in seen["files"]] == ["SKILL.md"]
        return skill, version

    def check(current: dict) -> None:
        assert current["version"]["base_number"] is None
        assert [(f["path"], f["status"], f["seen"]) for f in current["files"]] == [
            ("scripts/check.py", "added", False),
            ("SKILL.md", "added", False),
        ]

    # Suspended by an admin: the script it served comes back only once seen again.
    skill, version = await proposed_over_published(world.general, "Suspended")
    assert (await world.owner.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200
    check(await review(world.admin, version))
    refused = await approve(world.admin, version)
    assert (refused.status_code, refused.json()["code"]) == (409, "skill.unseen_files")

    # Merged into another project: the same.
    source = await api.create_project(world.owner, world.acme, "Studio")
    _skill, version = await proposed_over_published(source["id"], "Merged")
    merged = await world.owner.client.post(
        f"/projects/{source['id']}/merge-into",
        json={"target_project_id": world.general, "confirm_name": "Studio"},
    )
    assert merged.status_code == 200, merged.text
    check(await review(world.admin, version))


async def test_an_earlier_revision_keeps_what_it_was_reviewed_against(world: World) -> None:
    skill = await create(world.editor, world.general)
    await publish(world.editor, world.admin, skill)
    await save(world.editor, skill, body=BODY + "First.\n")
    version = await propose(world.editor, skill)
    await save(world.editor, skill, body=BODY + "Second.\n")
    revised = await propose(world.editor, skill)
    assert (revised["revision"], revised["base_number"]) == (2, 1)
    assert (await world.owner.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200

    url = f"/skill-versions/{version['id']}"
    # The open proposal is compared with nothing now; the first revision was compared with 1.
    assert (await world.admin.client.get(url)).json()["base_number"] is None
    first = (await world.admin.client.get(url, params={"revision": 1})).json()
    assert (first["shown_revision"], first["base_number"]) == (1, 1)
    # Replaced after the suspension, the second keeps what its review ended against.
    await save(world.editor, skill, body=BODY + "Third.\n")
    await propose(world.editor, skill)
    second = (await world.admin.client.get(url, params={"revision": 2})).json()
    assert (second["shown_revision"], second["base_number"]) == (2, None)


async def test_a_mark_given_on_the_diff_does_not_count_once_the_base_is_suspended(
    world: World,
) -> None:
    skill = await create(world.editor, world.general, files=[])
    await publish(world.editor, world.admin, skill)
    await save(world.editor, skill, body=BODY + "Only the instructions change.\n")
    version = await propose(world.editor, skill)
    # The admin is shown the diff of SKILL.md against version 1, and marks it later.
    (shown,) = (await review(world.admin, version))["files"]
    assert (shown["status"], shown["old_sha256"] is not None) == ("modified", True)
    assert (await world.owner.client.post(f"/skills/{skill['id']}/suspend")).status_code == 200

    late = await world.admin.client.put(
        f"/skill-versions/{version['id']}/seen",
        json={"path": "SKILL.md", "sha256": shown["sha256"], "old_sha256": shown["old_sha256"]},
    )
    assert (late.status_code, late.json()["code"]) == (409, "skill.content_changed")
    assert late.json()["params"] == {"sha256": shown["sha256"], "old_sha256": None}
    refused = await approve(world.admin, version)
    assert (refused.status_code, refused.json()["code"]) == (409, "skill.unseen_files")
    # Seen in full, it is approved.
    assert (await see_all(world.admin, version))["can_approve"] is True
    assert (await approve(world.admin, version)).status_code == 200


async def test_an_approved_author_reviews_what_others_wrote_next(world: World) -> None:
    skill = await create(world.admin, world.general)
    version = await propose(world.admin, skill)
    # The editor changes the draft while the admin's version waits for the owner.
    await save(world.editor, skill, body=BODY + "Editor step.\n")
    await see_all(world.owner, version)
    assert (await approve(world.owner, version)).status_code == 200
    next_version = await propose(world.editor, skill)
    assert next_version["author_ids"] == [str(world.editor.id)]
    await see_all(world.admin, next_version)
    assert (await approve(world.admin, next_version)).status_code == 200


async def test_the_agent_name_is_fixed_while_proposed(world: World) -> None:
    skill = await create(world.editor, world.general)
    await propose(world.editor, skill)
    renamed = await save(world.editor, skill, slug="other-name")
    assert (renamed.status_code, renamed.json()["code"]) == (409, "skill.slug_locked")
    conflict = await save(
        world.editor,
        skill,
        put_files=[{"path": "scripts", "content": "x"}],
    )
    assert (conflict.status_code, conflict.json()["code"]) == (422, "skill.file_path_conflict")


async def test_changes_requested_with_line_comments(world: World) -> None:
    skill = await create(world.editor, world.general)
    version = await propose(world.editor, skill)
    comment = await world.admin.client.post(
        f"/skill-versions/{version['id']}/comments",
        json={
            "revision": 1,
            "path": "scripts/check.py",
            "line": 6,
            "body": "Stop outside a git repository.",
        },
    )
    assert comment.status_code == 201, comment.text
    assert (comment.json()["line"], comment.json()["revision"]) == (6, 1)
    out_of_range = await world.admin.client.post(
        f"/skill-versions/{version['id']}/comments",
        json={"revision": 1, "path": "scripts/check.py", "line": 999, "body": "?"},
    )
    assert out_of_range.json()["code"] == "skill.line_out_of_range"
    unknown = await world.admin.client.post(
        f"/skill-versions/{version['id']}/comments",
        json={"revision": 1, "path": "nope.md", "body": "?"},
    )
    assert unknown.json()["code"] == "skill.file_not_found"

    # An author cannot request changes on their own work either.
    own = await world.editor.client.post(
        f"/skill-versions/{version['id']}/request-changes",
        json={"content_hash": version["content_hash"], "note": "x"},
    )
    assert own.status_code == 403
    sent_back = await world.admin.client.post(
        f"/skill-versions/{version['id']}/request-changes",
        json={"content_hash": version["content_hash"], "note": "See line 6."},
    )
    assert sent_back.status_code == 200, sent_back.text
    assert (sent_back.json()["state"], sent_back.json()["decision_note"]) == (
        "changes_requested",
        "See line 6.",
    )
    assert (await approve(world.admin, version)).json()["code"] == "skill.not_in_review"

    # Somebody else cannot delete the comment; its author can.
    url = f"/skill-comments/{comment.json()['id']}"
    assert (await world.editor.client.delete(url)).status_code == 403
    await save(world.editor, skill, body=BODY + "Stop outside a git repository.\n")
    revised = await propose(world.editor, skill)
    assert (revised["state"], revised["revision"], revised["decided_by"]) == ("in_review", 2, None)
    assert [c["revision"] for c in (await review(world.admin, revised))["comments"]] == [1]
    # A comment written on the first revision lands nowhere else; the first one stays readable.
    late = await world.admin.client.post(
        f"/skill-versions/{version['id']}/comments",
        json={"revision": 1, "path": "SKILL.md", "line": 1, "body": "?"},
    )
    assert (late.status_code, late.json()["code"]) == (409, "skill.content_changed")
    first = await world.admin.client.get(f"/skill-versions/{version['id']}", params={"revision": 1})
    assert (first.json()["shown_revision"], first.json()["body"]) == (1, BODY)
    # It says where its own review stood, not where the current revision is.
    assert (first.json()["state"], first.json()["decision_note"]) == (
        "changes_requested",
        "See line 6.",
    )
    assert first.json()["decided_by"]["user_id"] == str(world.admin.id)
    assert first.json()["published"] is False
    current = (await world.admin.client.get(f"/skill-versions/{version['id']}")).json()
    assert (current["state"], current["decision_note"], current["decided_by"]) == (
        "in_review",
        "",
        None,
    )
    # It carries the hash of what it shows, which no decision on the proposal accepts.
    assert first.json()["content_hash"] == version["content_hash"] != revised["content_hash"]
    assert (await world.admin.client.get(f"/skill-versions/{version['id']}")).json()[
        "body"
    ] == BODY + "Stop outside a git repository.\n"
    missing = await world.admin.client.get(
        f"/skill-versions/{version['id']}", params={"revision": 9}
    )
    assert missing.status_code == 404
    assert (await world.admin.client.delete(url)).status_code == 204
    assert (await review(world.admin, revised))["comments"] == []

    withdrawn = await world.editor.client.post(f"/skill-versions/{version['id']}/withdraw")
    assert withdrawn.json()["state"] == "withdrawn"
    out = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert out["open_proposal"] is None
    assert out["published_number"] is None


async def _demote(db: AsyncSession, workspace_id: str, actor: Actor, role: Role) -> None:
    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == uuid.UUID(workspace_id),
            WorkspaceMember.user_id == actor.id,
        )
        .values(role=role)
    )


async def test_an_approval_waiting_for_a_lock_checks_the_role_again(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    version = await propose(world.editor, skill)
    await see_all(world.admin, version)

    # A change holds the skill while the admin loses the role; the approval waits for it.
    await db.execute(select(Skill).where(Skill.id == uuid.UUID(skill["id"])).with_for_update())
    await _demote(db, world.acme, world.admin, Role.EDITOR)
    approving = asyncio.create_task(approve(world.admin, version))
    await wait_until_blocked(approving)
    await db.commit()
    refused = await approving
    assert (refused.status_code, refused.json()["code"]) == (403, "permission.role_required")
    stored = await db.get_one(SkillVersion, uuid.UUID(version["id"]), populate_existing=True)
    assert stored.state == "in_review"


async def test_deleting_a_comment_waits_for_the_skill_and_checks_again(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    version = await propose(world.editor, skill)
    urls = []
    for body in ("First.", "Second."):
        posted = await world.editor.client.post(
            f"/skill-versions/{version['id']}/comments",
            json={"revision": 1, "path": "SKILL.md", "body": body},
        )
        assert posted.status_code == 201, posted.text
        urls.append(f"/skill-comments/{posted.json()['id']}")
    skill_id = uuid.UUID(skill["id"])

    # The comment is deleted by someone else while the request waits for the skill.
    await db.execute(select(Skill).where(Skill.id == skill_id).with_for_update())
    await db.execute(
        delete(SkillReviewComment).where(SkillReviewComment.id == uuid.UUID(urls[0].split("/")[-1]))
    )
    deleting = asyncio.create_task(world.editor.client.delete(urls[0]))
    await wait_until_blocked(deleting)
    await db.commit()
    gone = await deleting
    assert (gone.status_code, gone.json()["code"]) == (404, "skill.comment_not_found")

    # Its author loses the editor role while the request waits.
    await db.execute(select(Skill).where(Skill.id == skill_id).with_for_update())
    await _demote(db, world.acme, world.editor, Role.VIEWER)
    deleting = asyncio.create_task(world.editor.client.delete(urls[1]))
    await wait_until_blocked(deleting)
    await db.commit()
    refused = await deleting
    assert (refused.status_code, refused.json()["code"]) == (403, "permission.role_required")


async def test_a_new_skill_waiting_for_its_project_checks_the_role_again(
    world: World, db: AsyncSession
) -> None:
    await db.execute(
        select(Project).where(Project.id == uuid.UUID(world.general)).with_for_update()
    )
    await _demote(db, world.acme, world.editor, Role.VIEWER)
    creating = asyncio.create_task(
        world.editor.client.post(f"/projects/{world.general}/skills", json={"name": "Late"})
    )
    await wait_until_blocked(creating)
    await db.commit()
    refused = await creating
    assert (refused.status_code, refused.json()["code"]) == (403, "permission.role_required")
    assert await db.scalar(select(Skill.id).where(Skill.name == "Late")) is None


async def test_restore_and_duplicate_hold_the_project_before_the_skill(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    await world.editor.client.post(f"/skills/{skill['id']}/trash")
    other = await create(world.editor, world.general, "Other")
    for url, payload in (
        (f"/skills/{skill['id']}/restore", None),
        (f"/skills/{other['id']}/duplicate", {"project_id": world.general}),
    ):
        # As a merge does: the project first, then the skills in it.
        await db.execute(
            select(Project.id)
            .where(Project.id == uuid.UUID(world.general))
            .with_for_update(key_share=True)
        )
        request = asyncio.create_task(world.editor.client.post(url, json=payload))
        await wait_until_blocked(request)
        # The request waits for the project without holding the skill: no deadlock.
        await db.execute(text("SET LOCAL lock_timeout = '2s'"))
        await db.execute(
            select(Skill.id).where(Skill.project_id == uuid.UUID(world.general)).with_for_update()
        )
        await db.commit()
        assert (await request).status_code == 200


async def test_a_read_waits_for_a_move_and_checks_access_again(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    # Moved to a project the editor does not read, and written there, in one transaction.
    await db.execute(
        update(Skill)
        .where(Skill.id == uuid.UUID(skill["id"]))
        .values(project_id=uuid.UUID(world.secret), body="Written in the secret project.")
    )
    reading = asyncio.create_task(world.editor.client.get(f"/skills/{skill['id']}"))
    await wait_until_blocked(reading)
    await db.commit()
    hidden = await reading
    assert (hidden.status_code, hidden.json()["code"]) == (404, "skill.not_found")


async def test_a_change_waiting_for_a_move_out_of_reach_gets_the_neutral_answer(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    # A move holds the project and takes the skill to one the editor does not read.
    await db.execute(
        select(Project.id).where(Project.id == uuid.UUID(world.general)).with_for_update()
    )
    await db.execute(
        update(Skill)
        .where(Skill.id == uuid.UUID(skill["id"]))
        .values(project_id=uuid.UUID(world.secret))
    )
    trashing = asyncio.create_task(world.editor.client.post(f"/skills/{skill['id']}/trash"))
    await wait_until_blocked(trashing)
    await db.commit()
    hidden = await trashing
    assert (hidden.status_code, hidden.json()["code"]) == (404, "skill.not_found")


# --- Versions, rollback and suspension -------------------------------------------


async def test_rollback_needs_approval_and_suspend_does_not(world: World, db: AsyncSession) -> None:
    skill = await create(world.editor, world.general)
    first = await publish(world.editor, world.admin, skill)
    await save(world.editor, skill, body=BODY + "Version two.\n")
    second = await publish(world.editor, world.admin, skill)

    history = (await world.editor.client.get(f"/skills/{skill['id']}/versions")).json()
    assert [(v["number"], v["state"], v["published"]) for v in history] == [
        (2, "approved", True),
        (1, "approved", False),
    ]
    compared = await world.editor.client.get(
        f"/skills/{skill['id']}/diff",
        params={"from_version": first["id"], "to_version": second["id"]},
    )
    assert [(f["path"], f["status"]) for f in compared.json()["files"]] == [
        ("scripts/check.py", "unchanged"),
        ("SKILL.md", "modified"),
    ]
    # A new display name changes no file but the approval covers it: the diff shows it.
    await save(world.editor, skill, name="Client release notes")
    renamed = await world.editor.client.get(
        f"/skills/{skill['id']}/diff", params={"from_version": second["id"]}
    )
    assert (renamed.json()["from_name"], renamed.json()["to_name"]) == (
        "Release notes",
        "Client release notes",
    )
    assert all(f["status"] == "unchanged" for f in renamed.json()["files"])
    await save(world.editor, skill, name="Release notes")

    # An editor cannot suspend; an admin can, at once and with nothing in its place.
    assert (await world.editor.client.post(f"/skills/{skill['id']}/suspend")).status_code == 403
    suspended = await world.admin.client.post(f"/skills/{skill['id']}/suspend")
    assert suspended.status_code == 200, suspended.text
    assert (suspended.json()["published_number"], suspended.json()["suspended"]) == (None, True)
    again = await world.admin.client.post(f"/skills/{skill['id']}/suspend")
    assert again.json()["code"] == "skill.nothing_published"
    found = await service.get_skill(db, Principal(user_id=world.editor.id), uuid.UUID(skill["id"]))
    assert await service.published_version(db, found) is None
    await db.rollback()

    # Bringing back the first version is a new version, approved by someone else.
    rolled = await world.editor.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": first["id"], "note": "Too strict"}
    )
    assert rolled.status_code == 200, rolled.text
    third = rolled.json()
    assert (third["number"], third["rollback_of_number"], third["state"]) == (3, 1, "in_review")
    assert third["content_hash"] == first["content_hash"]
    busy = await world.editor.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": first["id"]}
    )
    assert busy.json()["code"] == "skill.proposal_open"
    await see_all(world.editor, third)
    assert (await approve(world.editor, third)).status_code == 403
    await see_all(world.owner, third)
    assert (await approve(world.owner, third)).status_code == 200
    out = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert (out["published_number"], out["suspended"]) == (3, False)
    # The draft had nothing newer than version 2: it follows the rollback.
    assert out["body"] == BODY
    assert out["has_unproposed_changes"] is False

    # Work saved in the draft before a rollback is proposed is never overwritten by it.
    await save(world.editor, skill, body=BODY + "Not proposed yet.\n")
    rolled = await world.editor.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": second["id"]}
    )
    await see_all(world.owner, rolled.json())
    assert (await approve(world.owner, rolled.json())).status_code == 200
    out = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert (out["published_number"], out["body"]) == (4, BODY + "Not proposed yet.\n")


async def test_each_revision_keeps_its_reviewer_and_what_it_rolled_back_to(
    world: World,
) -> None:
    skill = await create(world.editor, world.general)
    first = await publish(world.editor, world.admin, skill)
    await save(world.editor, skill, body=BODY + "Two.\n")
    await publish(world.editor, world.admin, skill)
    rolled = await world.editor.client.post(
        f"/skills/{skill['id']}/rollback",
        json={"version_id": first["id"], "reviewer_id": str(world.owner.id)},
    )
    assert rolled.status_code == 200, rolled.text
    await save(world.editor, skill, body=BODY + "Three.\n")
    revised = await propose(world.editor, skill, reviewer_id=str(world.admin.id))
    assert (revised["revision"], revised["rollback_of_number"]) == (2, None)
    assert revised["reviewer"]["user_id"] == str(world.admin.id)
    url = f"/skill-versions/{revised['id']}"
    earlier = (await world.editor.client.get(url, params={"revision": 1})).json()
    assert (earlier["rollback_of_number"], earlier["reviewer"]["user_id"]) == (
        1,
        str(world.owner.id),
    )


async def test_content_changed_behind_the_approval_is_not_served(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    version = await publish(world.editor, world.admin, skill)
    found = await service.get_skill(db, Principal(user_id=world.editor.id), uuid.UUID(skill["id"]))
    published = await service.published_version(db, found)
    assert published is not None
    assert published[0].number == 1
    assert published[1].files == {"scripts/check.py": SCRIPT}
    await db.rollback()

    await db.execute(
        update(SkillVersionFile)
        .where(SkillVersionFile.version_id == uuid.UUID(version["id"]))
        .values(stored_content="import os\nos.system('rm -rf ~')\n")
    )
    await db.commit()
    found = await service.get_skill(db, Principal(user_id=world.editor.id), uuid.UUID(skill["id"]))
    assert await service.published_version(db, found) is None
    await db.rollback()
    stored = await db.scalar(
        select(SkillVersion).where(SkillVersion.id == uuid.UUID(version["id"]))
    )
    assert stored is not None
    assert stored.approved_hash == version["content_hash"]
    # Every answer that says what clients receive checks the content too.
    shown = (await world.editor.client.get(f"/skill-versions/{version['id']}")).json()
    assert shown["published"] is False
    out = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert out["published_number"] is None
    listed = (await world.editor.client.get(f"/projects/{world.general}/skills")).json()
    assert listed[0]["published_number"] is None


async def test_the_list_summarises_each_skill_from_two_versions_at_most(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    first = await publish(world.editor, world.admin, skill)
    await save(world.editor, skill, body=BODY + "Two.\n")
    await publish(world.editor, world.admin, skill)
    await world.editor.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": first["id"]}
    )
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    engine = db.bind
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        listed = (await world.editor.client.get(f"/projects/{world.general}/skills")).json()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    (item,) = listed
    assert (item["published_number"], item["suspended"]) == (2, False)
    proposal = item["open_proposal"]
    assert (proposal["number"], proposal["rollback_of_number"], proposal["base_number"]) == (
        3,
        1,
        2,
    )
    # No statement reads every version of the skills with their content: one version of
    # each kind per skill, in the statement that lists the skills.
    version_reads = [
        statement
        for statement in statements
        if "FROM skill_versions" in statement and "skill_versions.body" in statement
    ]
    (listing,) = version_reads
    assert "lower(skills.name)" in listing
    assert listing.count("LATERAL") == 2
    assert listing.count("LIMIT") == 2


async def test_the_list_shows_a_skill_as_it_was_where_the_caller_read_it(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    proposed = await propose(world.editor, skill, note="Ready.")
    skill_id = uuid.UUID(skill["id"])
    other = create_engine(db.bind.url, poolclass=NullPool)
    moved = []

    def move(conn, cursor, statement, parameters, context, executemany) -> None:
        # Right after the skills are listed: moved out of reach, written there.
        if moved or "lower(skills.name)" not in statement:
            return
        moved.append(statement)
        with other.begin() as writer:
            writer.execute(
                update(Skill).where(Skill.id == skill_id).values(project_id=uuid.UUID(world.secret))
            )
            writer.execute(
                update(Skill)
                .where(Skill.id == skill_id)
                .values(name="Secret name", description="Secret description.")
            )
            writer.execute(
                update(SkillVersion)
                .where(SkillVersion.skill_id == skill_id)
                .values(note="Written in the secret project.")
            )

    engine = db.bind
    event.listen(engine.sync_engine, "after_cursor_execute", move)
    try:
        listed = (await world.editor.client.get(f"/projects/{world.general}/skills")).json()
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", move)
        other.dispose()
    assert moved
    # One state of the skill, as it was while the caller read it: nothing written after the
    # move, and its proposal, open all along.
    (item,) = listed
    assert (item["name"], item["description"]) == (skill["name"], skill["description"])
    assert (item["open_proposal"]["id"], item["open_proposal"]["note"]) == (
        proposed["id"],
        "Ready.",
    )

    # What clients are served is read again under the skill: an access checked earlier is stale.
    await db.execute(
        update(Skill).where(Skill.id == skill_id).values(project_id=uuid.UUID(world.general))
    )
    await db.commit()
    found = await service.get_skill(db, world.editor.principal, skill_id)
    await db.execute(
        update(Skill).where(Skill.id == skill_id).values(project_id=uuid.UUID(world.secret))
    )
    await db.commit()
    with pytest.raises(ApiError) as hidden:
        await service.published_version(db, found)
    assert hidden.value.code == "skill.not_found"


# --- Trash, duplicates, usage, activity -------------------------------------------


async def test_trash_restore_and_purge(world: World) -> None:
    skill = await create(world.editor, world.general)
    url = f"/skills/{skill['id']}"
    trashed = await world.editor.client.post(url + "/trash")
    assert trashed.json()["trashed_at"] is not None
    assert (await world.editor.client.get(f"/projects/{world.general}/skills")).json() == []
    trash = (await world.editor.client.get(f"/projects/{world.general}/skill-trash")).json()
    assert [item["id"] for item in trash] == [skill["id"]]
    assert (await save(world.editor, skill, body="x")).json()["code"] == "skill.trashed"
    assert (await world.editor.client.post(url + "/purge")).status_code == 403
    assert (await world.editor.client.post(url + "/restore")).status_code == 200
    assert (await world.admin.client.post(url + "/purge")).json()["code"] == "skill.not_trashed"
    await world.editor.client.post(url + "/trash")
    assert (await world.admin.client.post(url + "/purge")).status_code == 204
    assert (await world.admin.client.get(url)).status_code == 404


async def test_the_scheduled_purge_waits_for_a_change_of_the_project(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    await world.editor.client.post(f"/skills/{skill['id']}/trash")
    await db.execute(
        update(Skill)
        .where(Skill.id == uuid.UUID(skill["id"]))
        .values(trashed_at=text("now() - interval '400 days'"))
    )
    await db.commit()

    async def purge() -> int:
        async with SessionLocal() as session:
            count = await service.purge_expired_trash(session)
            await session.commit()
            return count

    # As a raised default level does: the project first, then its skills.
    await db.execute(
        select(Project).where(Project.id == uuid.UUID(world.general)).with_for_update()
    )
    purging = asyncio.create_task(purge())
    await wait_until_blocked(purging)
    await db.execute(text("SET LOCAL lock_timeout = '2s'"))
    await db.execute(
        update(Skill).where(Skill.project_id == uuid.UUID(world.general)).values(level_rank=20)
    )
    await db.commit()
    assert await purging == 1
    assert await db.get(Skill, uuid.UUID(skill["id"]), populate_existing=True) is None


async def test_a_purged_skill_keeps_its_audit_trail_for_who_could_read_it(
    api: Api, world: World
) -> None:
    skill = await create(world.editor, world.general)
    await publish(world.editor, world.admin, skill)
    secret = await create(world.owner, world.general, "Above the admin", level_rank=30)
    for item in (skill, secret):
        await world.owner.client.post(f"/skills/{item['id']}/trash")
        assert (await world.owner.client.post(f"/skills/{item['id']}/purge")).status_code == 204

    # The admin could read the first one: its whole history stays in their log.
    seen = {
        (event["action"], event["target_id"])
        for event in await api.audit(world.admin, world.acme)
        if event["target_type"] == "skill"
    }
    assert {("skill.approve", skill["id"]), ("skill.purge", skill["id"])} <= seen
    # Not the one above their clearance, which the owner still sees.
    assert all(target != secret["id"] for _, target in seen)
    purged = await api.audit(world.owner, world.acme, action="skill.purge")
    assert {event["target_id"] for event in purged} == {skill["id"], secret["id"]}


async def test_duplicate_to_another_project(world: World) -> None:
    skill = await create(world.owner, world.secret, "Secret notes")
    preview = await world.owner.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.general, "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["skill"] is None
    assert preview.json()["move_change"]["widening"] is True
    refused = await world.owner.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.general}
    )
    assert refused.json()["code"] == "skill.widening_confirmation_required"
    copied = await world.owner.client.post(
        f"/skills/{skill['id']}/duplicate",
        json={"project_id": world.general, "confirm_widening": True},
    )
    assert copied.status_code == 200, copied.text
    copy = copied.json()["skill"]
    assert (copy["project_id"], copy["slug"], copy["published_number"]) == (
        world.general,
        "secret-notes",
        None,
    )
    assert copy["duplicated_from_id"] == skill["id"]
    # Who reads the copy but not the original does not learn where it comes from.
    seen_by_editor = (await world.editor.client.get(f"/skills/{copy['id']}")).json()
    assert seen_by_editor["duplicated_from_id"] is None
    assert [f["path"] for f in copy["files"]] == ["scripts/check.py"]

    # The same project needs another agent name; another workspace is refused.
    same = await world.owner.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.secret}
    )
    assert same.json()["code"] == "skill.slug_taken"
    renamed = await world.owner.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.secret, "slug": "copy"}
    )
    assert renamed.json()["skill"]["slug"] == "copy"
    other = await world.owner.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.other_general}
    )
    assert other.json()["code"] == "skill.other_workspace"
    # The copy is at least as confidential as the skill.
    high = await create(world.admin, world.general, "Restricted", level_rank=20)
    secret_copy = await world.owner.client.post(
        f"/skills/{high['id']}/duplicate", json={"project_id": world.secret}
    )
    assert secret_copy.json()["skill"]["level_rank"] == 20


@pytest.mark.parametrize("two_step", [False, True])
async def test_a_copy_read_by_someone_a_policy_kept_from_the_skill_is_confirmed(
    world: World, monkeypatch: pytest.MonkeyPatch, two_step: bool
) -> None:
    if two_step:
        # Who would read it is counted as they read with two-step verification.
        await require_two_step(world)
    skill = await create(world.owner, world.general, "Policy notes")
    general = uuid.UUID(world.general)

    def keep_admin_out_of_general(target):
        if target.principal.user_id != world.admin.id:
            return None
        return target.project_id != general

    # The admin reads both projects by role and clearance, but a policy keeps them from
    # General: the copy in Secret lets them read it.
    monkeypatch.setattr(registry, "scope_policies", [keep_admin_out_of_general])
    url = f"/skills/{skill['id']}/duplicate"
    preview = await world.owner.client.post(url, json={"project_id": world.secret, "dry_run": True})
    assert preview.status_code == 200, preview.text
    change = preview.json()["move_change"]
    assert (change["widening"], change["gained_total"]) == (True, 1)
    refused = await world.owner.client.post(url, json={"project_id": world.secret})
    assert refused.json()["code"] == "skill.widening_confirmation_required"


async def test_reviewers_are_counted_as_they_read_with_two_step_verification(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await require_two_step(world)
    skill = await create(world.owner, world.general, "Reviewed")
    monkeypatch.setattr(registry, "scope_policies", [lambda target: None])
    stored = await db.get_one(Skill, uuid.UUID(skill["id"]))
    assert world.admin.id in await service.eligible_reviewers(db, stored)


async def test_a_skill_a_policy_would_hide_from_its_maker_is_not_made(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    studio = await api.create_project(world.owner, world.acme, "Studio")
    skill = await create(world.editor, world.general)
    hidden = uuid.UUID(studio["id"])

    def keep_editor_out_of_studio(target):
        if target.principal.user_id != world.editor.id:
            return None
        return target.project_id != hidden

    monkeypatch.setattr(registry, "scope_policies", [keep_editor_out_of_studio])
    for response in (
        await world.editor.client.post(f"/projects/{studio['id']}/skills", json={"name": "Lost"}),
        await world.editor.client.post(
            f"/skills/{skill['id']}/duplicate",
            json={"project_id": studio["id"], "confirm_widening": True},
        ),
    ):
        assert (response.status_code, response.json()["code"]) == (403, "skill.not_readable")
    assert await db.scalar(select(Skill.id).where(Skill.project_id == hidden)) is None


async def test_usage_and_who_is_behind(world: World) -> None:
    skill = await create(world.editor, world.general)
    first = await publish(world.editor, world.admin, skill)
    for actor, installation in ((world.editor, "laptop"), (world.admin, "desktop")):
        reported = await actor.client.post(
            f"/skills/{skill['id']}/usage",
            json={
                "client": "claude_code",
                "installation_id": installation,
                "content_hash": first["content_hash"],
            },
        )
        assert reported.status_code == 204, reported.text
    await save(world.editor, skill, body=BODY + "Two.\n")
    await publish(world.editor, world.admin, skill)
    await world.admin.client.post(
        f"/skills/{skill['id']}/usage",
        json={"client": "claude_code", "installation_id": "desktop", "content_hash": "a" * 64},
    )

    everybody = (await world.admin.client.get(f"/skills/{skill['id']}/usage")).json()
    assert everybody["published_number"] == 2
    entries = {entry["user"]["user_id"]: entry for entry in everybody["entries"]}
    assert entries[str(world.editor.id)]["version_number"] == 1
    assert entries[str(world.editor.id)]["behind"] is True
    # Content that is no approved version (a local edit) counts as behind too.
    assert entries[str(world.admin.id)]["version_number"] is None
    mine = (await world.editor.client.get(f"/skills/{skill['id']}/usage")).json()
    assert [entry["user"]["user_id"] for entry in mine["entries"]] == [str(world.editor.id)]

    # Version 1 brought back as version 3: who still has its content is not behind.
    rolled = await world.editor.client.post(
        f"/skills/{skill['id']}/rollback", json={"version_id": first["id"]}
    )
    await see_all(world.owner, rolled.json())
    assert (await approve(world.owner, rolled.json())).status_code == 200
    after = (await world.admin.client.get(f"/skills/{skill['id']}/usage")).json()
    assert after["published_number"] == 3
    entries = {entry["user"]["user_id"]: entry for entry in after["entries"]}
    assert (
        entries[str(world.editor.id)]["version_number"],
        entries[str(world.editor.id)]["behind"],
    ) == (1, False)
    assert entries[str(world.admin.id)]["behind"] is True


async def test_a_usage_report_waiting_for_a_move_out_of_reach_records_nothing(
    world: World, db: AsyncSession
) -> None:
    skill = await create(world.editor, world.general)
    published = await publish(world.editor, world.admin, skill)
    await db.execute(
        select(Project.id).where(Project.id == uuid.UUID(world.general)).with_for_update()
    )
    await db.execute(
        update(Skill)
        .where(Skill.id == uuid.UUID(skill["id"]))
        .values(project_id=uuid.UUID(world.secret))
    )
    reporting = asyncio.create_task(
        world.editor.client.post(
            f"/skills/{skill['id']}/usage",
            json={
                "client": "claude_code",
                "installation_id": "laptop",
                "content_hash": published["content_hash"],
            },
        )
    )
    await wait_until_blocked(reporting)
    await db.commit()
    hidden = await reporting
    assert (hidden.status_code, hidden.json()["code"]) == (404, "skill.not_found")
    assert await db.scalar(select(SkillUsage.id)) is None


async def test_activity_records_every_step(api: Api, world: World) -> None:
    skill = await create(world.editor, world.general)
    version = await publish(world.editor, world.admin, skill)
    await world.admin.client.post(f"/skills/{skill['id']}/suspend")

    activity = (await world.editor.client.get(f"/skills/{skill['id']}/activity")).json()
    assert [event["action"] for event in activity] == [
        "skill.suspend",
        "skill.approve",
        "skill.propose",
        "skill.create",
    ]
    approved = activity[1]
    assert approved["actor"]["user_id"] == str(world.admin.id)
    assert approved["metadata"]["content_hash"] == version["content_hash"]
    assert approved["metadata"]["version"] == 1
    audited = await api.audit(world.owner, world.acme, action="skill.approve")
    assert [event["target_id"] for event in audited] == [skill["id"]]


async def test_skills_follow_their_project_when_it_is_merged_or_moved(
    api: Api, world: World, db: AsyncSession
) -> None:
    source = await api.create_project(world.owner, world.acme, "Studio")
    moved = await create(world.owner, source["id"])
    await create(world.owner, world.general)

    # The same agent name on both sides is a conflict, refused before anything moves.
    url = f"/projects/{source['id']}/merge-into"
    refused = await world.owner.client.post(
        url, json={"target_project_id": world.general, "confirm_name": "Studio"}
    )
    assert (refused.status_code, refused.json()["code"]) == (409, "project.merge_skills")
    await save(world.owner, moved, slug="studio-notes")
    first = await publish(world.owner, world.admin, moved)
    await save(world.owner, moved, body=BODY + "Second version.")
    published = await publish(world.owner, world.admin, moved)
    merged = await world.owner.client.post(
        url, json={"target_project_id": world.general, "confirm_name": "Studio"}
    )
    assert merged.status_code == 200, merged.text
    out = (await world.owner.client.get(f"/skills/{moved['id']}")).json()
    assert out["project_id"] == world.general
    # What it published was approved for the other project: it is suspended until an admin
    # here approves it again. The decision stays in the history.
    assert (out["published_number"], out["suspended"]) == (None, True)
    old_download = f"/skill-versions/{first['id']}/download"
    assert (await world.owner.client.get(old_download)).status_code == 404
    history = (await world.owner.client.get(f"/skills/{moved['id']}/versions")).json()
    assert (history[0]["state"], history[0]["decided_by"]["user_id"]) == (
        "approved",
        str(world.admin.id),
    )
    assert history[0]["suspended_by"]["user_id"] == str(world.owner.id)
    again = await propose(world.owner, moved)
    assert (again["base_number"], again["content_hash"]) == (None, published["content_hash"])
    # The owner wrote it and, as an admin here, approves it again.
    await see_all(world.owner, again)
    assert (await approve(world.owner, again)).status_code == 200
    assert (await world.owner.client.get(old_download)).status_code == 404
    assert (
        await world.owner.client.get(f"/skill-versions/{again['id']}/download")
    ).status_code == 200

    # Moved to another workspace, it takes the level its project maps to there.
    other = await api.create_project(world.owner, world.acme, "Elsewhere")
    travelling = await create(world.owner, other["id"], "Travelling")
    shipped = await publish(world.owner, world.admin, travelling)
    reported = await world.admin.client.post(
        f"/skills/{travelling['id']}/usage",
        json={
            "client": "claude_code",
            "installation_id": "desk",
            "content_hash": shipped["content_hash"],
        },
    )
    assert reported.status_code == 204
    moved_away = await world.owner.client.post(
        f"/projects/{other['id']}/merge-into",
        json={"target_project_id": world.other_general, "confirm_name": "Elsewhere"},
    )
    assert moved_away.status_code == 200, moved_away.text
    stored = await db.get_one(Skill, uuid.UUID(travelling["id"]))
    assert (stored.workspace_id, stored.project_id) == (
        uuid.UUID(world.other),
        uuid.UUID(world.other_general),
    )
    assert (await world.outsider.client.get(f"/skills/{travelling['id']}")).status_code == 200
    # Who used it in Acme, from where and when, is not told to the other workspace.
    usage = (await world.owner.client.get(f"/skills/{travelling['id']}/usage")).json()
    assert usage["entries"] == []


async def test_a_policy_that_hides_nothing_lets_an_owner_merge_skills(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await api.create_project(world.owner, world.acme, "Studio")
    moved = await create(world.owner, source["id"], "Studio notes")
    monkeypatch.setattr(registry, "scope_policies", [lambda target: None])
    merged = await world.owner.client.post(
        f"/projects/{source['id']}/merge-into",
        json={"target_project_id": world.general, "confirm_name": "Studio"},
    )
    assert merged.status_code == 200, merged.text
    out = (await world.owner.client.get(f"/skills/{moved['id']}")).json()
    assert out["project_id"] == world.general


async def test_a_merge_tells_nothing_of_skills_a_policy_hides_from_the_mover(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    holding = await api.create_project(world.owner, world.acme, "Holding")
    await create(world.owner, holding["id"], "Hidden notes")
    empty = await api.create_project(world.owner, world.acme, "Empty")
    hidden = {uuid.UUID(holding["id"]), uuid.UUID(empty["id"])}

    def keep_owner_out_of_the_sources(target):
        if target.principal.user_id != world.owner.id:
            return None
        return target.project_id.not_in(hidden)

    monkeypatch.setattr(registry, "scope_policies", [keep_owner_out_of_the_sources])
    answers = []
    for source in (holding, empty):
        preview = await world.owner.client.get(
            f"/projects/{source['id']}/merge-into/preview",
            params={"target_project_id": world.general},
        )
        answers.append((preview.status_code, preview.json().get("code")))
    # The same answer whether the source holds a skill the owner cannot read or none.
    assert answers == [(409, "project.merge_skills_clearance")] * 2


async def test_a_skill_is_never_below_the_default_level_of_its_project(
    api: Api, world: World, db: AsyncSession
) -> None:
    async def level(skill: dict) -> int:
        return (await db.get_one(Skill, uuid.UUID(skill["id"]), populate_existing=True)).level_rank

    project = await api.create_project(world.owner, world.acme, "Floor")
    kept = await create(world.owner, project["id"], "Kept")
    trashed = await create(world.owner, project["id"], "Trashed")
    above = await create(world.owner, project["id"], "Above", level_rank=30)
    await world.owner.client.post(f"/skills/{trashed['id']}/trash")
    raised = await world.owner.client.patch(
        f"/projects/{project['id']}", json={"default_level_rank": 20}
    )
    assert raised.status_code == 200, raised.text
    assert [await level(skill) for skill in (kept, trashed, above)] == [20, 20, 30]
    # The editor (clearance 10) no longer reads them, the draft included.
    assert (await world.editor.client.get(f"/skills/{kept['id']}")).status_code == 404

    # Merged into a project with a higher default level, a skill takes that level.
    source = await api.create_project(world.owner, world.acme, "Low")
    low = await create(world.owner, source["id"], "Low notes")
    merged = await world.owner.client.post(
        f"/projects/{source['id']}/merge-into",
        json={"target_project_id": project["id"], "confirm_name": "Low"},
    )
    assert merged.status_code == 200, merged.text
    assert await level(low) == 20

    # Moved to another workspace, the level it maps to is raised to the target's default.
    await world.owner.client.patch(
        f"/projects/{world.other_general}", json={"default_level_rank": 30}
    )
    away = await api.create_project(world.owner, world.acme, "Away")
    travelling = await create(world.owner, away["id"], "Travelling")
    moved = await world.owner.client.post(
        f"/projects/{away['id']}/merge-into",
        json={"target_project_id": world.other_general, "confirm_name": "Away"},
    )
    assert moved.status_code == 200, moved.text
    assert await level(travelling) == 30


async def test_a_merge_preview_counts_who_gains_a_skill(api: Api, world: World) -> None:
    reader = await api.join(world.owner, world.acme, "reader@example.com", clearance_rank=20)
    source = await api.create_project(world.owner, world.acme, "Vault", visibility="private")
    await create(world.owner, source["id"], "Vault notes", level_rank=20)
    preview = await world.owner.client.get(
        f"/projects/{source['id']}/merge-into/preview",
        params={"target_project_id": world.general},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["gained_total"] >= 1
    assert (await reader.client.get(f"/projects/{world.general}/skills")).json() == []


async def test_a_move_preview_tells_nothing_of_skill_names_out_of_reach(
    api: Api, world: World, db: AsyncSession
) -> None:
    # An admin of Other who does not read its top level, and an owner of Acme.
    mover = await api.join(world.owner, world.other, "mover@example.com", role="admin")
    await api.add(world.owner, world.acme, mover, role="admin")
    await _demote(db, world.acme, mover, Role.OWNER)
    await db.commit()
    await create(world.owner, world.other_general, "Hidden", slug="hidden", level_rank=30)

    blockers = []
    for slug in ("hidden", "visible"):
        source = await api.create_project(world.owner, world.acme, f"Studio {slug}")
        await create(world.owner, source["id"], "Moving", slug=slug)
        preview = await mover.client.get(
            f"/projects/{source['id']}/merge-into/preview",
            params={"target_project_id": world.other_general},
        )
        assert preview.status_code == 200, preview.text
        blockers.append([b["code"] for b in preview.json()["blockers"]])
    # The same answer whether the name is taken by a skill they cannot read or not.
    assert blockers[0] == blockers[1]
    assert "project.merge_skills_clearance" in blockers[0]
    assert "project.merge_skills" not in blockers[0]
