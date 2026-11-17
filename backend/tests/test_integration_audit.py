"""The audit log of bots, webhooks, guests and scheduled messages: nothing about direct
conversations, and no name, topic or text of a private channel."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent

from .bot_support import add_bot, install_bot
from .conftest import Api, World
from .messaging import add_member, create_channel, open_direct
from .test_guests import invite_guest
from .test_scheduled_messages import run_due, schedule


async def test_integrations_audit_neither_direct_conversations_nor_private_channels(
    api: Api, world: World, db: AsyncSession
) -> None:
    private = await create_channel(
        world.editor, world.general, "acquisition-of-initech", is_private=True
    )
    topic = await world.editor.client.patch(
        f"/conversations/{private['id']}", json={"topic": "merger talks with Initech"}
    )
    assert topic.status_code == 200, topic.text
    direct = await open_direct(world.editor, world.acme, world.viewer)
    bot = await install_bot(world.admin, world.acme)
    assert (await add_bot(world.editor, private, bot)).status_code == 200
    assert (await add_bot(world.editor, direct, bot)).status_code == 200
    hook = await world.editor.client.post(
        f"/conversations/{private['id']}/webhooks",
        json={"name": "Initech deal room", "auth": "header"},
    )
    assert hook.status_code == 201, hook.text
    assert (await add_member(world.editor, private, world.admin)).status_code == 200
    await invite_guest(api, world.admin, world.acme, "gina@partner.example.com", private)
    item = await schedule(world.editor, private, "the Initech offer is 40M")
    await world.editor.client.post(f"/conversations/{private['id']}/archive")
    await run_due(db, item["id"])

    rows = list(await db.scalars(select(AuditEvent)))
    await db.commit()
    text = str([(row.action, row.target_id, row.details) for row in rows])
    for hidden in ("Initech", "initech", "acquisition", "merger", "40M"):
        assert hidden not in text, hidden
    assert str(direct["id"]) not in text
    actions = {row.action for row in rows}
    assert {"conversation_bot.add", "webhook.create", "invite.create"} <= actions
    assert not [
        row
        for row in rows
        if row.target_id == direct["id"]
        or (row.details or {}).get("conversation_id") == direct["id"]
    ]
