"""Action items of a meeting: proposed for review, and approved into the rows of a tracker."""

import asyncio
import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionLocal
from syna.meeting_actions.models import MeetingActionRow
from syna.meeting_actions.parsing import written_actions
from syna.memory import service
from syna.memory.content import SourceItem
from syna.memory.models import MemoryItem
from syna.pages.models import ContentDependency, Page
from syna.permissions import UNLIMITED_CLEARANCE, Role, WorkspaceAccess
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, ProjectVisibility

from .conftest import Api, World, wait_until_blocked
from .database_support import add_property, create_database
from .test_permissions import add_to_project
from .test_templates import make_preset

BODY = """Meeting on 2026-11-23 at 09:00 UTC, 28 minutes.

## Summary

### Action items
- [ ] Not a task of the meeting

## Action items

- [x] Fix the CSV export (Olivia Owner)
- [ ] Prepare the answer for support (Editor)
- [ ] Share a sample file with QA (Elena Villa)
- [ ] Review the export (CSV)
- [ ] Review the export (CSV)

## Transcript

**Elena Villa** · 00:05
Hello.
## Action items
- [ ] Said out loud, not written by the provider
"""


async def meeting(
    db: AsyncSession,
    project_id: str,
    *,
    level_rank: int = 10,
    body: str = BODY,
    external_id: str | None = None,
    metadata: dict | None = None,
) -> uuid.UUID:
    result = await service.upsert_source_item(
        db,
        connection_id=uuid.UUID(int=7),
        project_id=uuid.UUID(project_id),
        level_rank=level_rank,
        source_type="transcripts",
        item=SourceItem(
            external_id=external_id or str(uuid.uuid4()),
            type="transcript",
            title="Sync export",
            body=body,
            metadata=metadata or {"participants": ["Elena Villa", "Olivia Owner"]},
        ),
    )
    await db.commit()
    return result.item.id


async def proposals(actor, item_id) -> dict:
    response = await actor.client.get(f"/memory/items/{item_id}/action-items")
    assert response.status_code == 200, response.text
    return response.json()


async def approve(actor, item_id, database_id, entries):
    return await actor.client.post(
        f"/memory/items/{item_id}/action-items",
        json={"database_id": database_id, "items": entries},
    )


def test_only_the_first_section_of_a_meeting_counts() -> None:
    names = {"olivia owner", "editor", "elena villa"}
    written = written_actions(BODY, names)
    assert [(a.text, a.owner, a.done) for a in written] == [
        ("Fix the CSV export", "Olivia Owner", True),
        ("Prepare the answer for support", "Editor", False),
        ("Share a sample file with QA", "Elena Villa", False),
        ("Review the export (CSV)", None, False),
        ("Review the export (CSV)", None, False),
    ]
    # Identical lines are told apart, and an id does not depend on the other lines.
    assert len({a.id for a in written}) == 5
    assert (
        written_actions(BODY.replace("- [x] Fix the CSV export (Olivia Owner)\n", ""), names)[0].id
        == written[1].id
    )


async def test_owners_are_matched_by_name_to_members(world: World, db) -> None:
    item_id = await meeting(db, world.general)
    found = await proposals(world.editor, item_id)

    by_text = {item["text"]: item for item in found["items"]}
    assert by_text["Prepare the answer for support"]["user_id"] == str(world.editor.id)
    assert by_text["Fix the CSV export"]["user_id"] == str(world.owner.id)
    # A person of the meeting who is not a member keeps their name and nobody is assigned.
    elena = by_text["Share a sample file with QA"]
    assert (elena["owner_name"], elena["user_id"]) == ("Elena Villa", None)
    # Brackets that name nobody stay in the text.
    assert "Review the export (CSV)" in by_text
    assert by_text["Review the export (CSV)"]["owner_name"] is None
    assert all(not item["created"] for item in found["items"])


async def test_only_trackers_the_caller_can_edit_are_offered(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    await create_database(world.owner, world.general, "Plain list")
    await make_preset(world.owner, world.secret, "issue-tracker")
    item_id = await meeting(db, world.general)

    [target] = (await proposals(world.editor, item_id))["targets"]
    assert target["id"] == tracker["id"]
    assert target["assignee_property_id"]
    assert target["due_property_id"]
    assert [option["name"] for option in target["type_options"]] == ["Task", "Bug", "Story"]

    # A viewer reads the meeting but has no database to add to.
    open_meeting = await meeting(db, world.general, level_rank=0)
    assert (await proposals(world.viewer, open_meeting))["targets"] == []


async def test_approving_creates_the_rows_once(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    found = await proposals(world.editor, item_id)
    [target] = found["targets"]
    support = next(i for i in found["items"] if i["text"].startswith("Prepare"))

    response = await approve(
        world.editor,
        item_id,
        tracker["id"],
        [
            {
                "id": support["id"],
                "title": "Prepare the answer for customers",
                "values": {
                    target["assignee_property_id"]: [support["user_id"]],
                    target["due_property_id"]: "2026-11-27",
                    target["type_property_id"]: target["type_options"][0]["id"],
                },
            }
        ],
    )
    assert response.status_code == 201, response.text
    [row] = response.json()["rows"]
    assert row["title"] == "Prepare the answer for customers"
    assert row["key"].endswith("-1")

    detail = (await world.editor.client.get(f"/database-rows/{row['id']}")).json()
    assert detail["values"][target["assignee_property_id"]] == [support["user_id"]]
    assert detail["values"][target["due_property_id"]]["start"] == "2026-11-27"
    # The row cites the meeting it came from.
    references = (await world.editor.client.get(f"/pages/{row['id']}/references")).json()
    assert [c["item_id"] for c in references["citations"]] == [str(item_id)]

    again = await proposals(world.editor, item_id)
    done = next(i for i in again["items"] if i["id"] == support["id"])
    assert done["created"]
    assert done["row"]["id"] == row["id"]

    repeated = await approve(
        world.editor, item_id, tracker["id"], [{"id": support["id"], "title": "Again"}]
    )
    assert repeated.status_code == 409
    assert repeated.json()["code"] == "meeting_actions.already_created"


async def test_a_trashed_row_keeps_its_action_item_until_it_is_deleted_for_good(
    world: World, db
) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    [first, *_] = (await proposals(world.editor, item_id))["items"]
    created = await approve(
        world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "A"}]
    )
    row_id = created.json()["rows"][0]["id"]

    async def live_rows() -> int:
        return len(
            list(
                await db.scalars(
                    select(Page.id)
                    .join(MeetingActionRow, MeetingActionRow.row_id == Page.id)
                    .where(Page.trashed_at.is_(None))
                )
            )
        )

    # In the trash the row is not shown, but the action item is still created: a restore
    # must not find a second row for it.
    assert (await world.editor.client.delete(f"/database-rows/{row_id}")).status_code == 204
    trashed = (await proposals(world.editor, item_id))["items"][0]
    assert trashed["created"]
    assert trashed["row"] is None
    again = await approve(world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "B"}])
    assert again.status_code == 409
    assert again.json()["code"] == "meeting_actions.already_created"
    assert await live_rows() == 0

    restored = await world.editor.client.post(f"/database-rows/{row_id}/restore")
    assert restored.status_code == 200, restored.text
    shown = (await proposals(world.editor, item_id))["items"][0]
    assert shown["row"]["id"] == row_id
    assert await live_rows() == 1
    assert len(list(await db.scalars(select(MeetingActionRow.id)))) == 1

    # Once the row is deleted for good, the action item can be created again.
    assert (await world.editor.client.delete(f"/database-rows/{row_id}")).status_code == 204
    purged = await world.admin.client.post(f"/database-rows/{row_id}/purge")
    assert purged.status_code == 204, purged.text
    free = (await proposals(world.editor, item_id))["items"][0]
    assert not free["created"]
    second = await approve(
        world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "C"}]
    )
    assert second.status_code == 201, second.text
    assert await live_rows() == 1


async def test_approving_needs_rights_on_the_database(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general, level_rank=0)
    [first, *_] = (await proposals(world.editor, item_id))["items"]
    entry = [{"id": first["id"], "title": "A"}]

    # A viewer cannot even open the database; an editor of another workspace cannot either.
    assert (await approve(world.viewer, item_id, tracker["id"], entry)).status_code == 404
    assert (await approve(world.outsider, item_id, tracker["id"], entry)).status_code == 404
    unknown = await approve(world.editor, item_id, tracker["id"], [{"id": "nope", "title": "A"}])
    assert unknown.status_code == 422


async def test_rows_never_lower_the_level_of_the_meeting(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general, level_rank=20)
    [first, *_] = (await proposals(world.admin, item_id))["items"]

    created = await approve(
        world.admin, item_id, tracker["id"], [{"id": first["id"], "title": "A"}]
    )
    assert created.status_code == 201, created.text
    row_id = created.json()["rows"][0]["id"]
    page = (await world.admin.client.get(f"/pages/{row_id}")).json()
    assert page["level_rank"] == 20
    # Someone cleared for less neither reads the row nor sees which row it became.
    assert (await world.editor.client.get(f"/pages/{row_id}")).status_code == 404


async def test_other_items_have_no_action_items(world: World, db) -> None:
    note = await world.owner.client.post(
        "/memory/items",
        json={"project_id": world.general, "title": "Note", "body": "## Action items\n- [ ] x"},
    )
    found = await proposals(world.owner, note.json()["id"])
    assert found == {"items": [], "targets": []}


async def test_what_is_said_in_a_transcript_never_adds_items() -> None:
    raw = "Intro.\n\n## Transcript\n\n## Action items\n- [ ] Said out loud"
    assert written_actions(raw) == []


async def test_items_that_differ_only_in_brackets_keep_their_own_identity() -> None:
    first = written_actions(
        "## Action items\n- [ ] Review the export (CSV)\n- [ ] Review the export (PDF)"
    )
    swapped = written_actions(
        "## Action items\n- [ ] Review the export (PDF)\n- [ ] Review the export (CSV)"
    )
    assert first[0].id == swapped[1].id
    assert first[1].id == swapped[0].id


async def test_two_members_with_one_name_are_not_guessed(world: World, db) -> None:
    body = "## Action items\n- [ ] Call them (Editor)"
    item_id = await meeting(db, world.general, body=body)
    # The admin of the workspace is renamed like the editor.
    response = await world.admin.client.patch("/auth/me", json={"name": "Editor"})
    assert response.status_code == 200, response.text
    [item] = (await proposals(world.editor, item_id))["items"]
    assert (item["user_id"], item["owner_ambiguous"]) == (None, True)
    assert item["owner_name"] == "Editor"


async def test_the_row_keeps_the_meeting_as_an_input(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    [first, *_] = (await proposals(world.editor, item_id))["items"]
    created = await approve(
        world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "A"}]
    )
    row_id = uuid.UUID(created.json()["rows"][0]["id"])

    dependency = await db.scalar(
        select(ContentDependency).where(ContentDependency.target_id == row_id)
    )
    assert dependency is not None
    assert dependency.source_ids == [item_id]


async def test_a_private_project_meeting_is_not_copied_into_a_wider_project(
    world: World, db
) -> None:
    wide = await make_preset(world.owner, world.general, "issue-tracker")
    inside = await make_preset(world.owner, world.secret, "issue-tracker")
    item_id = await meeting(db, world.secret)
    found = await proposals(world.owner, item_id)
    assert [target["id"] for target in found["targets"]] == [inside["id"]]

    [first, *_] = found["items"]
    refused = await approve(world.owner, item_id, wide["id"], [{"id": first["id"], "title": "A"}])
    assert refused.status_code == 409
    assert refused.json()["code"] == "content.source_audience"
    accepted = await approve(
        world.owner, item_id, inside["id"], [{"id": first["id"], "title": "A"}]
    )
    assert accepted.status_code == 201, accepted.text


async def test_a_long_action_can_be_approved_under_a_shorter_title(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    long = "Prepare " + "the answer " * 40
    item_id = await meeting(db, world.general, body=f"## Action items\n- [ ] {long}")
    [item] = (await proposals(world.editor, item_id))["items"]
    assert item["text"] == long.strip()
    created = await approve(
        world.editor, item_id, tracker["id"], [{"id": item["id"], "title": item["text"][:255]}]
    )
    assert created.status_code == 201, created.text
    too_long = await approve(
        world.editor, item_id, tracker["id"], [{"id": item["id"], "title": item["text"]}]
    )
    assert too_long.status_code == 422


async def test_an_action_written_on_several_lines_is_one_item() -> None:
    written = written_actions(
        "## Action items\n- [ ] Send the file\n  with the new header (Olivia Owner)\n\n- [ ] Next",
        {"olivia owner"},
    )
    assert [(a.text, a.owner) for a in written] == [
        ("Send the file with the new header", "Olivia Owner"),
        ("Next", None),
    ]


async def test_the_person_property_a_tracker_assigns_by_is_the_one_filled(world: World, db) -> None:
    tracker = await create_database(world.owner, world.general, "Plan")
    reviewer = await add_property(world.owner, tracker, "Reviewer", "person")
    owner = await add_property(world.owner, tracker, "Owner", "person")
    await add_property(world.owner, tracker, "State", "status")
    configured = await world.owner.client.patch(
        f"/databases/{tracker['id']}", json={"task_settings": {"assigned_property": owner["id"]}}
    )
    assert configured.status_code == 200, configured.text
    item_id = await meeting(db, world.general)

    [target] = (await proposals(world.editor, item_id))["targets"]
    assert target["assignee_property_id"] == owner["id"] != reviewer["id"]


async def test_a_database_that_is_not_a_tracker_receives_nothing(world: World, db) -> None:
    plain = await create_database(world.owner, world.general, "Plain list")
    await add_property(world.owner, plain, "Owner", "person")
    item_id = await meeting(db, world.general)
    [first, *_] = (await proposals(world.editor, item_id))["items"]

    refused = await approve(world.editor, item_id, plain["id"], [{"id": first["id"], "title": "A"}])
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "meeting_actions.not_a_tracker"


async def test_a_tracker_that_lost_its_status_receives_nothing(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    found = await proposals(world.editor, item_id)
    [first, *_] = found["items"]
    [target] = found["targets"]
    status = next(p for p in tracker["properties"] if p["type"] == "status")
    removed = await world.owner.client.delete(
        f"/databases/{tracker['id']}/properties/{status['id']}"
    )
    assert removed.status_code in (200, 204), removed.text

    assert (await proposals(world.editor, item_id))["targets"] == []
    refused = await approve(
        world.editor, item_id, target["id"], [{"id": first["id"], "title": "A"}]
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "meeting_actions.not_a_tracker"


async def test_a_source_project_made_private_while_approving_stops_the_approval(
    world: World, db, api: Api
) -> None:
    """The approval waits for a pending visibility change and checks the audience again."""
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    ops = await api.create_project(world.owner, world.acme, "Ops")
    await add_to_project(world.owner, ops["id"], world.editor)
    item_id = await meeting(db, ops["id"])
    [first, *_] = (await proposals(world.editor, item_id))["items"]

    async with SessionLocal() as changing:
        await changing.execute(
            update(Project)
            .where(Project.id == uuid.UUID(ops["id"]))
            .values(visibility=ProjectVisibility.PRIVATE)
        )
        approving = asyncio.create_task(
            approve(world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "A"}])
        )
        await wait_until_blocked(approving)
        assert not approving.done()
        await changing.commit()
    response = await approving

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "content.source_audience"
    assert await db.scalar(select(MeetingActionRow.id)) is None


async def test_a_meeting_moved_while_approving_stops_the_approval(
    world: World, db, api: Api
) -> None:
    """The meeting is read again under its lock: a move made meanwhile is not missed."""
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    ops = await api.create_project(world.owner, world.acme, "Ops")
    await add_to_project(world.owner, ops["id"], world.editor)
    item_id = await meeting(db, world.general)
    [first, *_] = (await proposals(world.editor, item_id))["items"]

    async with SessionLocal() as changing:
        await changing.execute(
            update(MemoryItem)
            .where(MemoryItem.id == item_id)
            .values(project_id=uuid.UUID(ops["id"]))
        )
        approving = asyncio.create_task(
            approve(world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "A"}])
        )
        await wait_until_blocked(approving)
        assert not approving.done()
        await changing.commit()
    response = await approving

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "meeting_actions.moved"
    assert await db.scalar(select(MeetingActionRow.id)) is None


async def test_an_editor_downgraded_while_approving_creates_nothing(world: World, db) -> None:
    """The approver's role is read again once the grants are locked."""
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    [first, *_] = (await proposals(world.editor, item_id))["items"]
    owner = WorkspaceAccess(world.owner.id, uuid.UUID(world.acme), Role.OWNER, UNLIMITED_CLEARANCE)

    async with SessionLocal() as changing:
        await workspaces.update_member(
            changing, owner, world.editor.id, role=Role.VIEWER, clearance_rank=None, status=None
        )
        approving = asyncio.create_task(
            approve(world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "A"}])
        )
        await wait_until_blocked(approving)
        assert not approving.done()
        await changing.commit()
    response = await approving

    assert response.status_code in (403, 404), response.text
    assert await db.scalar(select(MeetingActionRow.id)) is None


async def test_an_approved_item_keeps_its_link_when_only_its_owner_changes(
    world: World, db
) -> None:
    body = "## Action items\n- [ ] Prepare the answer for support (Editor)"
    item_id = await meeting(db, world.general, body=body, external_id="sync-1")
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    [first] = (await proposals(world.editor, item_id))["items"]
    created = await approve(
        world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "A"}]
    )
    assert created.status_code == 201, created.text

    # The next synchronization hands the same action to someone else.
    again = await meeting(
        db,
        world.general,
        body=body.replace("(Editor)", "(Elena Villa)"),
        external_id="sync-1",
    )
    assert again == item_id
    [after] = (await proposals(world.editor, item_id))["items"]
    assert after["owner_name"] == "Elena Villa"
    assert after["id"] == first["id"]
    assert after["created"]
    assert after["row"]["id"] == created.json()["rows"][0]["id"]


async def test_an_assignee_the_provider_gave_is_the_owner_even_if_nobody_has_that_name(
    world: World, db
) -> None:
    body = "## Action items\n- [ ] Send the contract (Zoe Stranger)\n- [ ] Book the room (Annex)"
    item_id = await meeting(
        db,
        world.general,
        body=body,
        metadata={
            "participants": [],
            "action_owners": [{"text": "Send the contract", "assignee": "Zoe Stranger"}],
        },
    )
    found = {i["text"]: i for i in (await proposals(world.editor, item_id))["items"]}

    zoe = found["Send the contract"]
    assert (zoe["owner_name"], zoe["user_id"], zoe["owner_ambiguous"]) == (
        "Zoe Stranger",
        None,
        False,
    )
    # A transcript imported before that, or text that only looks like an owner, stays text.
    assert found["Book the room (Annex)"]["owner_name"] is None


async def test_the_approver_is_the_reporter_of_the_issue(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    found = await proposals(world.admin, item_id)
    [target] = found["targets"]
    support = next(i for i in found["items"] if i["text"].startswith("Prepare"))
    reporter = next(p for p in tracker["properties"] if p["name"] == "Reporter")

    # The admin approves an action given to the editor, and tries to name someone else.
    created = await approve(
        world.admin,
        item_id,
        tracker["id"],
        [
            {
                "id": support["id"],
                "title": "Prepare the answer",
                "values": {
                    target["assignee_property_id"]: [support["user_id"]],
                    reporter["id"]: [str(world.viewer.id)],
                },
            }
        ],
    )
    assert created.status_code == 201, created.text
    detail = (
        await world.admin.client.get(f"/database-rows/{created.json()['rows'][0]['id']}")
    ).json()
    assert detail["values"][target["assignee_property_id"]] == [str(world.editor.id)]
    assert detail["values"][reporter["id"]] == [str(world.admin.id)]


async def test_the_reporter_cannot_be_named_by_its_name_either(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    found = await proposals(world.admin, item_id)
    support = next(i for i in found["items"] if i["text"].startswith("Prepare"))
    reporter = next(p for p in tracker["properties"] if p["name"] == "Reporter")

    # The id first and the name after it: the later key must not win.
    created = await approve(
        world.admin,
        item_id,
        tracker["id"],
        [
            {
                "id": support["id"],
                "title": "Prepare the answer",
                "values": {
                    reporter["id"]: [str(world.admin.id)],
                    "Reporter": [str(world.viewer.id)],
                },
            }
        ],
    )
    assert created.status_code == 201, created.text
    detail = (
        await world.admin.client.get(f"/database-rows/{created.json()['rows'][0]['id']}")
    ).json()
    assert detail["values"][reporter["id"]] == [str(world.admin.id)]


async def test_an_assignee_with_brackets_of_its_own_is_still_the_owner() -> None:
    body = "## Action items\n- [ ] Send the contract (Sam (Vendor))\n- [ ] Book the room (Annex)"
    [contract, room] = written_actions(body, set(), {("send the contract", "sam (vendor)")})
    assert (contract.text, contract.owner) == ("Send the contract", "Sam (Vendor)")
    assert (room.text, room.owner) == ("Book the room (Annex)", None)


async def test_identical_actions_keep_their_links_when_their_order_changes(
    world: World, db
) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    body = (
        "## Action items\n- [ ] Review the export (Elena Villa)"
        "\n- [ ] Review the export (Olivia Owner)"
    )
    item_id = await meeting(db, world.general, body=body, external_id="sync-2")
    [elena, _] = (await proposals(world.editor, item_id))["items"]
    assert elena["owner_name"] == "Elena Villa"
    created = await approve(
        world.editor, item_id, tracker["id"], [{"id": elena["id"], "title": "A"}]
    )
    assert created.status_code == 201, created.text

    # The next synchronization lists the same two actions the other way round.
    lines = body.splitlines()
    swapped = "\n".join([lines[0], lines[2], lines[1]])
    assert await meeting(db, world.general, body=swapped, external_id="sync-2") == item_id
    [olivia, elena_again] = (await proposals(world.editor, item_id))["items"]
    assert (olivia["owner_name"], olivia["created"]) == ("Olivia Owner", False)
    assert elena_again["id"] == elena["id"]
    assert elena_again["created"]
    assert elena_again["row"]["id"] == created.json()["rows"][0]["id"]

    again = await approve(world.editor, item_id, tracker["id"], [{"id": elena["id"], "title": "B"}])
    assert again.status_code == 409
    other = await approve(
        world.editor, item_id, tracker["id"], [{"id": olivia["id"], "title": "C"}]
    )
    assert other.status_code == 201, other.text


async def test_identical_actions_take_the_free_places_in_order() -> None:
    body = "## Action items\n- [ ] Review (Elena Villa)\n- [ ] Review (Olivia Owner)"
    names = {"elena villa", "olivia owner"}
    first, second = written_actions(body, names)
    assert first.id != second.id
    # Nothing linked yet for the second: it takes the place left, whoever it is given to.
    reversed_ = written_actions(
        "## Action items\n- [ ] Review (Olivia Owner)\n- [ ] Review (Elena Villa)",
        names,
        linked={first.id: "elena villa"},
    )
    assert [(a.owner, a.id) for a in reversed_] == [
        ("Olivia Owner", second.id),
        ("Elena Villa", first.id),
    ]
    # A reassigned action keeps the place it was approved at.
    [only] = written_actions(
        "## Action items\n- [ ] Review (Olivia Owner)", names, linked={first.id: "elena villa"}
    )
    assert only.id == first.id
