"""Action items of a meeting: proposed for review, and approved into the rows of a tracker."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna.meeting_actions.parsing import written_actions
from syna.memory import service
from syna.memory.content import SourceItem

from .conftest import World
from .database_support import create_database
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
    db: AsyncSession, project_id: str, *, level_rank: int = 10, body: str = BODY
) -> uuid.UUID:
    result = await service.upsert_source_item(
        db,
        connection_id=uuid.UUID(int=7),
        project_id=uuid.UUID(project_id),
        level_rank=level_rank,
        source_type="transcripts",
        item=SourceItem(
            external_id=str(uuid.uuid4()),
            type="transcript",
            title="Sync export",
            body=body,
            metadata={"participants": ["Elena Villa", "Olivia Owner"]},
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
    written = written_actions(BODY)
    assert [(a.text, a.bracketed, a.done) for a in written] == [
        ("Fix the CSV export", "Olivia Owner", True),
        ("Prepare the answer for support", "Editor", False),
        ("Share a sample file with QA", "Elena Villa", False),
        ("Review the export", "CSV", False),
        ("Review the export", "CSV", False),
    ]
    # Identical lines are told apart, and an id does not depend on the other lines.
    assert len({a.id for a in written}) == 5
    assert (
        written_actions(BODY.replace("- [x] Fix the CSV export (Olivia Owner)\n", ""))[0].id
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


async def test_a_trashed_row_lets_the_item_be_created_again(world: World, db) -> None:
    tracker = await make_preset(world.owner, world.general, "issue-tracker")
    item_id = await meeting(db, world.general)
    [first, *_] = (await proposals(world.editor, item_id))["items"]
    created = await approve(
        world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "A"}]
    )
    row_id = created.json()["rows"][0]["id"]

    assert (await world.editor.client.delete(f"/database-rows/{row_id}")).status_code == 204
    after = (await proposals(world.editor, item_id))["items"][0]
    assert not after["created"]
    assert after["row"] is None

    second = await approve(
        world.editor, item_id, tracker["id"], [{"id": first["id"], "title": "B"}]
    )
    assert second.status_code == 201, second.text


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
