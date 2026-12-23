"""The files posted in a conversation, in one list."""

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import create_channel, post
from .test_mcp_conversations import token


async def _upload(actor, channel: dict, name: str) -> str:
    sent = await actor.client.post(
        f"/conversations/{channel['id']}/attachments", files={"file": (name, b"x", "text/plain")}
    )
    assert sent.status_code == 201, sent.text
    return sent.json()["id"]


async def test_files_are_listed_newest_first_for_who_reads_the_conversation(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "drawings", level_rank=0)
    url = f"/conversations/{channel['id']}/files"
    plan = await _upload(world.editor, channel, "plan.txt")
    root = await post(world.editor, channel, "The plan", attachment_ids=[plan])
    note = await _upload(world.editor, channel, "note.txt")
    reply = await post(
        world.editor, channel, "A note", attachment_ids=[note], thread_root_id=root["id"]
    )
    gone = await _upload(world.editor, channel, "gone.txt")
    deleted = await post(world.editor, channel, "Wrong one", attachment_ids=[gone])
    assert (await world.editor.client.delete(f"/messages/{deleted['id']}")).status_code == 204
    # Uploaded and not posted: nobody else's business yet.
    await _upload(world.editor, channel, "draft.txt")

    page = (await world.viewer.client.get(url)).json()
    assert [
        (item["file"]["file_name"], item["message_id"], item["thread_root_id"])
        for item in page["items"]
    ] == [("note.txt", reply["id"], root["id"]), ("plan.txt", root["id"], None)]
    assert page["has_more"] is False
    first = (await world.viewer.client.get(url, params={"limit": 1})).json()
    assert ([item["file"]["id"] for item in first["items"]], first["has_more"]) == ([note], True)
    rest = (await world.viewer.client.get(url, params={"limit": 1, "offset": 1})).json()
    assert ([item["file"]["id"] for item in rest["items"]], rest["has_more"]) == ([plan], False)

    hidden = await create_channel(world.admin, world.general, "board", is_private=True)
    refused = await world.viewer.client.get(f"/conversations/{hidden['id']}/files")
    assert refused.status_code == 404

    async with connect(await token(api, world.viewer, include_conversations=True)) as client:
        listed = await ok(client, "list_conversation_files", conversation_id=channel["id"])
        assert [file["file_name"] for file in listed.data["files"]] == ["note.txt", "plan.txt"]
        outside = await call(client, "list_conversation_files", conversation_id=hidden["id"])
        assert outside.error["code"] == "conversation.not_found"
