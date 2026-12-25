"""Groups of people mentioned together in conversations."""

import uuid

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .messaging import create_channel, post
from .test_mcp_conversations import token


async def _group(world: World, name: str, *people: Actor) -> dict:
    created = await world.admin.client.post(
        f"/workspaces/{world.acme}/mention-groups",
        json={"name": name, "member_ids": [str(person.id) for person in people]},
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _mentions(actor: Actor, message: dict) -> list[str]:
    listed = await actor.client.get("/notifications")
    assert listed.status_code == 200, listed.text
    return [item["kind"] for item in listed.json()["items"] if message["id"] in str(item)]


async def test_a_group_notifies_its_people_who_read_the_conversation(world: World) -> None:
    group = await _group(world, "@Design", world.viewer, world.editor, world.admin)
    assert group["name"] == "design"
    public = await create_channel(world.editor, world.general, "launch", level_rank=0)
    news = await post(world.editor, public, f"[[group:{group['id']}]] have a look")
    assert news["mentions"] == [{"type": "group", "id": group["id"]}]
    assert await _mentions(world.viewer, news) == ["mention"]
    assert await _mentions(world.admin, news) == ["mention"]
    # Whoever writes is not told of their own message.
    assert await _mentions(world.editor, news) == []

    private = await create_channel(world.editor, world.general, "secret", is_private=True)
    hidden = await post(world.editor, private, f"[[group:{group['id']}]] keep this")
    assert await _mentions(world.viewer, hidden) == []

    # A group that does not exist here refers to nothing.
    lost = await post(world.editor, public, f"[[group:{uuid.uuid4()}]] hello")
    assert lost["mentions"] == []


async def test_an_edit_notifies_the_people_of_a_group_once(world: World) -> None:
    group = await _group(world, "design", world.viewer)
    public = await create_channel(world.editor, world.general, "launch", level_rank=0)
    draft = await post(world.editor, public, "Have a look")
    for body in (f"[[group:{group['id']}]] look", f"[[group:{group['id']}]] look now"):
        edited = await world.editor.client.patch(f"/messages/{draft['id']}", json={"body": body})
        assert edited.status_code == 200, edited.text
    assert await _mentions(world.viewer, draft) == ["mention"]


async def test_only_admins_keep_groups_of_members(world: World) -> None:
    url = f"/workspaces/{world.acme}/mention-groups"
    group = await _group(world, "design", world.viewer)
    body = {"name": "sales", "member_ids": []}
    assert (await world.editor.client.post(url, json=body)).status_code == 403
    assert (await world.editor.client.put(f"{url}/{group['id']}", json=body)).status_code == 403
    assert (await world.editor.client.delete(f"{url}/{group['id']}")).status_code == 403
    assert (await world.viewer.client.get(url)).json() == [group]

    for name, code in (
        ("design", "mention_group.name_taken"),
        ("everyone", "mention_group.invalid_name"),
        ("two words", "mention_group.invalid_name"),
        ("", "mention_group.invalid_name"),
    ):
        refused = await world.admin.client.post(url, json={"name": name, "member_ids": []})
        assert refused.json()["code"] == code, name
    stranger = await world.admin.client.post(
        url, json={"name": "x", "member_ids": [str(uuid.uuid4())]}
    )
    assert stranger.json()["code"] == "mention_group.not_a_member"
    changed = await world.admin.client.put(f"{url}/{group['id']}", json=body)
    assert (changed.json()["name"], changed.json()["member_ids"]) == ("sales", [])
    assert (await world.admin.client.delete(f"{url}/{group['id']}")).status_code == 204
    assert (await world.viewer.client.get(url)).json() == []


async def test_agents_keep_groups_with_the_role_of_their_person(api: Api, world: World) -> None:
    async with connect(await token(api, world.admin, include_conversations=True)) as client:
        saved = await ok(
            client,
            "save_mention_group",
            workspace_id=world.acme,
            name="design",
            member_ids=[str(world.viewer.id)],
        )
        group_id = str(saved.data["group"]["id"])
        listed = await ok(client, "list_mention_groups", workspace_id=world.acme)
        assert [group["name"] for group in listed.data["groups"]] == ["design"]
        await ok(client, "delete_mention_group", workspace_id=world.acme, group_id=group_id)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        refused = await call(
            client, "save_mention_group", workspace_id=world.acme, name="mine", member_ids=[]
        )
        assert refused.error is not None
        empty = await ok(client, "list_mention_groups", workspace_id=world.acme)
        assert empty.data["groups"] == []


async def test_a_change_made_on_an_old_group_is_refused(world: World) -> None:
    group = await _group(world, "design", world.viewer, world.editor)
    url = f"/workspaces/{world.acme}/mention-groups/{group['id']}"
    read = {"name": group["name"], "member_ids": group["member_ids"]}
    fewer = {"name": "design", "member_ids": [str(world.viewer.id)]}
    saved = await world.admin.client.put(url, json={**fewer, "before": read})
    assert saved.status_code == 200, saved.text
    renamed = await world.owner.client.put(url, json={**read, "name": "ux", "before": read})
    assert (renamed.status_code, renamed.json()["code"]) == (409, "mention_group.changed")
    assert (await world.viewer.client.get(url.rsplit("/", 1)[0])).json() == [
        {**fewer, "id": group["id"]}
    ]
