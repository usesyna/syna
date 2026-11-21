"""References in messages resolved for the reader: per message and in one batch."""

import uuid

from .conftest import World
from .database_support import create_database
from .messaging import create_channel, post
from .test_comments import note, page
from .test_whiteboards import create as create_board


def test_page_redaction_resolves_shortcut_collapsed_and_multiline_markdown_links():
    from syna.messaging.references import page_ids, without_pages

    draft = uuid.uuid4()
    other = uuid.uuid4()
    body = (
        "> - Keep **this** [first\r\n"
        ">   secret][link], [second secret][], [third secret], and [public].\r\n\r\n"
        f"[link]: <syna:page/{draft}>\r\n"
        '  "sensitive link title"\r\n'
        f"[second secret]: /pages/{draft}\r\n"
        f"[third secret]: /pages/{draft}\r\n"
        f"[public]: /pages/{other}"
    )
    assert page_ids(body) == {draft, other}
    assert without_pages(body, {draft}) == (
        f"> - Keep **this** , , , and [public].\r\n\r\n[public]: /pages/{other}"
    )


async def test_the_pages_a_message_links_to_resolve_for_the_reader(world: World) -> None:
    open_page = await page(world.editor, world.general, "Roadmap")
    channel = await create_channel(world.editor, world.general, "launch")
    message = await post(world.editor, channel, f"see [[page:{open_page['id']}]]")

    response = await world.editor.client.get(f"/messages/{message['id']}/references")

    assert response.status_code == 200, response.text
    [mention] = response.json()["pages"]
    assert (mention["state"], mention["title"]) == ("available", "Roadmap")


async def test_private_page_link_redacts_a_composer_label_with_escaped_brackets(world):
    from .test_pages import create

    author, reader = world.editor, world.owner
    draft = await create(author, world.general, "Roadmap", private=True)
    channel = await create_channel(author, world.general, "launch")
    body = rf"Keep **this** [Roadmap \[internal\]](/pages/{draft['id']}) and [the site](https://example.org)."
    message = await post(author, channel, body)
    assert message["body"] == body

    response = await reader.client.get(f"/messages/{message['id']}")

    assert response.status_code == 200, response.text
    assert response.json()["body"] == "Keep **this**  and [the site](https://example.org)."


# --- Many messages at once --------------------------------------------------


async def lookup(actor, *messages: dict, expect: int = 200) -> list[dict]:
    response = await actor.client.post(
        "/message-references", json={"message_ids": [message["id"] for message in messages]}
    )
    assert response.status_code == expect, response.text
    return response.json()["references"] if expect == 200 else []


def by_id(references: list[dict]) -> dict[str, dict]:
    return {reference["id"]: reference for reference in references}


async def test_a_page_of_messages_resolves_in_one_call(world: World) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap", level_rank=0)
    board = await page(world.owner, world.general, "Board plan", level_rank=20)
    gone = await page(world.editor, world.general, "Old plan", level_rank=0)
    news = await note(world.owner, world.general, "Launch news")
    secret_news = await note(world.owner, world.general, "Board notes", level_rank=20)
    launch = await create_channel(world.editor, world.general, "launch")
    reorg = await create_channel(world.admin, world.general, "reorg", is_private=True)
    first = await post(
        world.admin,
        launch,
        f"[[user:{world.editor.id}]] [[user:{world.viewer.id}]] [[page:{roadmap['id']}]] "
        f"[[page:{board['id']}]] [[page:{gone['id']}]] [[everyone]]",
    )
    second = await post(
        world.admin,
        launch,
        f"[[memory:{news['id']}]] [[memory:{secret_news['id']}]] [[channel:{launch['id']}]] "
        f"[[channel:{reorg['id']}]] [[user:{world.editor.id}]]",
    )
    await world.editor.client.delete(f"/pages/{gone['id']}")

    references = by_id(await lookup(world.editor, first, second))

    assert len(references) == 7
    assert references[str(world.editor.id)] == {
        "type": "user",
        "id": str(world.editor.id),
        "state": "available",
        "title": "Editor",
        "kind": None,
        "level_rank": None,
        "project_id": None,
        "page_id": None,
        "whiteboard_id": None,
    }
    assert references[str(world.viewer.id)]["title"] == "Viewer"
    assert (references[roadmap["id"]]["title"], references[roadmap["id"]]["kind"]) == (
        "Roadmap",
        "doc",
    )
    assert references[roadmap["id"]]["level_rank"] == 0
    assert gone["id"] not in references
    assert board["id"] not in references
    assert references[news["id"]]["title"] == "Launch news"
    assert (references[launch["id"]]["title"], references[launch["id"]]["kind"]) == (
        "launch",
        "channel",
    )
    for hidden in (secret_news["id"], reorg["id"]):
        assert references[hidden] == {
            "type": references[hidden]["type"],
            "id": hidden,
            "state": "restricted",
            "title": None,
            "kind": None,
            "level_rank": None,
            "project_id": None,
            "page_id": None,
            "whiteboard_id": None,
        }
    assert "Board" not in str(references)
    assert "reorg" not in str(references)
    # The same answer, in the order the references appear, for someone who may read more.
    wider = await lookup(world.admin, first, second)
    assert [reference["id"] for reference in wider][:2] == [
        str(world.editor.id),
        str(world.viewer.id),
    ]
    assert by_id(wider)[board["id"]]["title"] == "Board plan"


async def test_references_of_messages_the_caller_cannot_read_are_not_answered(
    world: World,
) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap", level_rank=0)
    private = await create_channel(world.admin, world.general, "reorg", is_private=True)
    inside = await post(world.admin, private, f"[[page:{roadmap['id']}]]")
    unknown = {"id": "00000000-0000-4000-8000-000000000000"}

    assert await lookup(world.editor, inside, unknown) == []
    assert await lookup(world.owner, inside) == []
    assert [r["state"] for r in await lookup(world.admin, inside)] == ["available"]


async def test_people_who_left_and_things_of_other_workspaces_are_never_named(
    world: World,
) -> None:
    other_page = await page(world.outsider, world.other_general, "Other plan", level_rank=0)
    other_note = await note(world.outsider, world.other_general, "Other note")
    launch = await create_channel(world.editor, world.general, "launch")
    message = await post(
        world.editor,
        launch,
        f"[[user:{world.viewer.id}]] [[user:{world.outsider.id}]] "
        f"[[page:{other_page['id']}]] [[memory:{other_note['id']}]]",
    )
    # An outsider is no member of Acme: not kept as a mention when the message was written.
    assert [m["type"] for m in message["mentions"]] == ["user", "page", "memory"]
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert removed.status_code == 204, removed.text

    references = by_id(await lookup(world.editor, message))

    assert references[str(world.viewer.id)]["state"] == "removed"
    assert references[str(world.viewer.id)]["title"] is None
    assert other_page["id"] not in references
    assert references[other_note["id"]]["state"] == "restricted"
    assert references[other_note["id"]]["title"] is None


async def test_the_batch_is_bounded_and_closed_to_guests_bots_and_tokens(world: World, api) -> None:
    launch = await create_channel(world.editor, world.general, "launch")
    message = await post(world.editor, launch, f"[[user:{world.viewer.id}]]")
    many = [str(uuid.uuid4()) for _ in range(101)]

    too_many = await world.editor.client.post("/message-references", json={"message_ids": many})
    assert too_many.status_code == 422
    empty = await world.editor.client.post("/message-references", json={"message_ids": []})
    assert empty.status_code == 422
    # A token without the conversations option never receives conversation text.
    client, _ = await api.token(world.editor)
    refused = await client.post("/message-references", json={"message_ids": [message["id"]]})
    assert refused.status_code == 200
    assert refused.json() == {"references": []}
    client, _ = await api.token(world.editor, include_conversations=True)
    allowed = await client.post("/message-references", json={"message_ids": [message["id"]]})
    assert [r["title"] for r in allowed.json()["references"]] == ["Viewer"]


async def test_whiteboards_and_databases_resolve_as_for_one_message(world: World) -> None:
    board = await create_board(world.owner, world.general, "Sketch", level_rank=0)
    hidden = await create_board(world.owner, world.general, "Reorg", level_rank=30)
    database = await create_database(world.owner, world.general, "Customers", level_rank=0)
    launch = await create_channel(world.editor, world.general, "launch", level_rank=0)
    message = await post(
        world.editor,
        launch,
        f"[[whiteboard:{board['id']}]] [[whiteboard:{hidden['id']}]] [[page:{database['id']}]]",
    )

    found = by_id(await lookup(world.viewer, message))
    assert found[board["id"]] == {
        "type": "whiteboard",
        "id": board["id"],
        "state": "available",
        "title": "Sketch",
        "kind": "whiteboard",
        "level_rank": 0,
        "project_id": world.general,
        "page_id": None,
        "whiteboard_id": None,
    }
    assert hidden["id"] not in found
    assert (found[database["id"]]["type"], found[database["id"]]["kind"]) == ("page", "database")

    single = await world.viewer.client.get(f"/messages/{message['id']}/references")
    assert [(b["whiteboard_id"], b["state"], b["title"]) for b in single.json()["whiteboards"]] == [
        (board["id"], "available", "Sketch"),
    ]


async def test_a_guest_member_elsewhere_resolves_only_the_people_they_share_a_conversation_with(
    api, world: World
) -> None:
    from .test_guests import invite_guest

    channel = await create_channel(world.editor, world.general, "partners", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    # A member of another workspace: not a guest everywhere.
    await api.add(world.owner, world.other, guest, role="viewer", clearance_rank=0)
    message = await post(
        world.editor, channel, f"ask [[user:{world.admin.id}]] or [[user:{world.editor.id}]]"
    )

    found = by_id(await lookup(guest, message))
    assert found[str(world.editor.id)]["state"] == "available"
    hidden = found[str(world.admin.id)]
    # Like anything the caller cannot reach: a placeholder and nothing else.
    assert hidden["state"] == "restricted"
    assert all(value is None for key, value in hidden.items() if key not in ("type", "id", "state"))
    assert "Admin" not in str(found)
    # Who can read the channel is not something a guest of it is told.
    refused = await guest.client.post(
        f"/conversations/{channel['id']}/can-read", json={"user_ids": [str(world.admin.id)]}
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "permission.guest_not_allowed"
