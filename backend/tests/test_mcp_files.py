"""The files of a project through the MCP server: list them, trash and restore several."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.auth.principal import principal_of_token
from syna.db import SessionLocal
from syna.mcp import content, tools
from syna.mcp.invoke import invoke

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .test_project_files import paste, shows, storage_dir, upload  # noqa: F401
from .test_whiteboards_embedding import paragraph, store
from .test_whiteboards_nesting import page


async def token(api: Api, actor: Actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


def line_of(text: str, name: str) -> str:
    [line] = [line for line in text.splitlines() if line.startswith(f"- {name} [")]
    return line


async def test_list_files_answers_one_line_per_file_in_text(api: Api, world: World) -> None:
    pixels = b"\x89PNG\r\n\x1a\nsame pixels"
    pasted = await paste(world.editor, world.general, "shot.png", pixels, "image/png")
    [copy] = await upload(world.editor.client, world.general, ("shot copy.png", pixels))
    await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    agent, _ = await api.token(world.editor)
    await upload(agent, world.general, ("report.pdf", b"%PDF-1.4 report"))
    host = await page(world.editor, world.general, "Release notes", level_rank=10)
    await store(host["id"], paragraph("Screens"), shows(pasted["id"], "image"))

    async with connect(await token(api, world.editor), structured=False) as client:
        everything = await ok(client, "list_files", project_id=world.general)
        assert everything.data == {}
        text = everything.text
        assert f"- shot.png [image, 19 B] attachment={pasted['id']} · Editor · " in line_of(
            text, "shot.png"
        )
        assert f"memory_item={copy['item']['id']} · " in line_of(text, "shot copy.png")
        assert line_of(text, "shot.png").endswith("· in 1 page")
        assert line_of(text, "shot copy.png").endswith(f"· copy of {pasted['id']}")
        assert copy["item"]["id"] in line_of(text, "shot copy.png")
        assert line_of(text, "notes.txt").endswith("· in no page")
        assert " · agent of Editor · " in line_of(text, "report.pdf")
        assert "(More:" not in text

        unused = await ok(client, "list_files", project_id=world.general, filter="unused")
        assert "notes.txt" in unused.text
        assert "shot.png" not in unused.text
        pdfs = await ok(client, "list_files", project_id=world.general, type="pdf")
        assert "report.pdf" in pdfs.text
        assert "notes.txt" not in pdfs.text
        agents = await ok(client, "list_files", project_id=world.general, agent=True)
        assert "report.pdf" in agents.text
        assert "notes.txt" not in agents.text
        mine = await ok(
            client, "list_files", project_id=world.general, uploader_id=str(world.editor.id)
        )
        assert "notes.txt" in mine.text
        assert "report.pdf" not in mine.text
        named = await ok(client, "list_files", project_id=world.general, query="COPY")
        assert "shot copy.png" in named.text
        assert "shot.png [" not in named.text

        first = await ok(client, "list_files", project_id=world.general, limit=1)
        cursor = first.text.rsplit("cursor=", 1)[1].split(".)")[0]
        second = await ok(client, "list_files", project_id=world.general, limit=1, cursor=cursor)
        assert line_of(first.text, "report.pdf")
        assert "report.pdf" not in second.text
        empty = await ok(client, "list_files", project_id=world.general, type="sheet")
        assert "No file here that you can read." in empty.text


async def test_list_files_leaves_out_what_the_token_cannot_read(
    api: Api, world: World, db: AsyncSession
) -> None:
    await upload(world.editor.client, world.general, ("plan.txt", b"the plan"))
    await upload(world.admin.client, world.general, ("vault.txt", b"vault"), level_rank="20")
    async with connect(await token(api, world.editor), structured=False) as client:
        seen = await ok(client, "list_files", project_id=world.general)
        assert "plan.txt" in seen.text
        assert "vault" not in seen.text
        # The trash is for editors only, and a project out of reach is not found.
        async with connect(await token(api, world.viewer), structured=False) as reader:
            refused = await call(reader, "list_files", project_id=world.general, trashed=True)
            assert refused.error["code"] == "permission.role_required"
            hidden = await call(reader, "list_files", project_id=world.secret)
            assert hidden.error["code"] == "project.not_found"


async def test_list_files_is_read_again_before_it_leaves(api: Api, world: World) -> None:
    [notes] = await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    _, created = await api.token(world.editor)
    async with SessionLocal() as session:
        principal = await principal_of_token(session, uuid.UUID(created["id"]))
    assert principal is not None
    arguments = {"project_id": str(world.general)}

    async def raise_file(call: tools.Call, outcome: tools.Outcome) -> Sequence[content.Guide]:
        async with SessionLocal() as session:
            await session.execute(
                text("UPDATE attachments SET level_rank = 20 WHERE id = :id"),
                {"id": notes["attachment_id"]},
            )
            await session.commit()
        return ()

    refused = await invoke(principal, tools.MCP, "list_files", arguments, after=raise_file)
    assert refused.outcome is None
    assert refused.error is not None
    assert refused.error.code == "server.busy"


async def test_trash_and_restore_files_move_several_at_once_and_are_audited(
    api: Api, world: World, db: AsyncSession
) -> None:
    pasted = await paste(
        world.editor, world.general, "shot.png", b"\x89PNG\r\n\x1a\nx", "image/png"
    )
    [notes] = await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    ids = [pasted["id"], notes["item"]["id"]]
    async with connect(await token(api, world.editor), structured=False) as client:
        trashed = await ok(client, "trash_files", project_id=world.general, ids=ids)
        assert "Moved 2 files to the trash." in trashed.text
        live = await ok(client, "list_files", project_id=world.general)
        assert "No file here that you can read." in live.text
        bin_ = await ok(client, "list_files", project_id=world.general, trashed=True)
        assert "shot.png" in bin_.text
        assert "notes.txt" in bin_.text
        assert "deleted for good" in bin_.text

        restored = await ok(client, "restore_files", project_id=world.general, ids=ids)
        assert "Took 2 files out of the trash." in restored.text
        back = await ok(client, "list_files", project_id=world.general)
        assert "shot.png" in back.text
        assert "notes.txt" in back.text

        # All or none: one file that is not in the trash keeps the others where they are.
        refused = await call(client, "restore_files", project_id=world.general, ids=ids)
        assert refused.error["code"] == "file.not_found"
        await ok(client, "trash_files", project_id=world.general, ids=[ids[0]])
        refused = await call(client, "restore_files", project_id=world.general, ids=ids)
        assert refused.error["code"] == "file.not_found"
        assert (
            "shot.png"
            in (await ok(client, "list_files", project_id=world.general, trashed=True)).text
        )

    events = (await db.scalars(select(AuditEvent).where(AuditEvent.action == "mcp.write"))).all()
    tools = [event.details["tool"] for event in events]
    assert tools.count("trash_files") == 2
    assert tools.count("restore_files") == 1
    first = next(e for e in events if e.details["tool"] == "trash_files")
    assert first.details["item_ids"] == [notes["item"]["id"]]
    assert first.details["attachment_ids"] == [pasted["id"]]

    # Purged, the page's file is known still to who reads every level (as an attachment,
    # not as a memory item the log never placed).
    await db.execute(text("DELETE FROM attachments WHERE id = :id"), {"id": pasted["id"]})
    await db.commit()
    logged = await api.audit(world.owner, world.acme, action="mcp.write")
    assert first.id in {uuid.UUID(entry["id"]) for entry in logged}


async def test_trashing_a_file_the_token_cannot_read_looks_like_a_missing_one(
    api: Api, world: World
) -> None:
    [mine] = await upload(world.editor.client, world.general, ("plan.txt", b"the plan"))
    [vault] = await upload(world.admin.client, world.general, ("vault.txt", b"v"), level_rank="20")
    hidden, missing = vault["item"]["id"], str(uuid.uuid4())
    async with connect(await token(api, world.editor), structured=False) as client:
        one = await call(
            client, "trash_files", project_id=world.general, ids=[mine["item"]["id"], hidden]
        )
        other = await call(
            client, "trash_files", project_id=world.general, ids=[mine["item"]["id"], missing]
        )
        assert one.is_error
        assert one.text.replace(hidden, "ID") == other.text.replace(missing, "ID")
        # Nothing was trashed along the way.
        assert "plan.txt" in (await ok(client, "list_files", project_id=world.general)).text
    async with connect(await token(api, world.admin), structured=False) as client:
        assert "vault.txt" in (await ok(client, "list_files", project_id=world.general)).text


async def test_a_read_only_token_or_a_viewer_cannot_trash_or_restore_files(
    api: Api, world: World
) -> None:
    [notes] = await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    ids = [notes["item"]["id"]]
    async with connect(await token(api, world.editor, read_only=True), structured=False) as client:
        listed = {tool.name for tool in (await client.list_tools()).tools}
        assert "list_files" in listed
        assert not listed & {"trash_files", "restore_files"}
        refused = await call(client, "trash_files", project_id=world.general, ids=ids)
        assert refused.is_error
    async with connect(await token(api, world.viewer), structured=False) as client:
        refused = await call(client, "trash_files", project_id=world.general, ids=ids)
        assert refused.error["code"] == "permission.role_required"
        refused = await call(client, "restore_files", project_id=world.general, ids=ids)
        assert refused.error["code"] == "permission.role_required"
    async with connect(await token(api, world.editor), structured=False) as client:
        assert "notes.txt" in (await ok(client, "list_files", project_id=world.general)).text


async def test_an_imported_file_is_listed_but_cannot_be_trashed_alone(
    api: Api, world: World, db: AsyncSession
) -> None:
    pasted = await paste(
        world.editor, world.general, "scan.png", b"\x89PNG\r\n\x1a\nx", "image/png"
    )
    await db.execute(
        text("UPDATE attachments SET purpose = 'import_asset' WHERE id = :id"), {"id": pasted["id"]}
    )
    await db.commit()
    async with connect(await token(api, world.editor), structured=False) as client:
        listed = await ok(client, "list_files", project_id=world.general)
        assert f"{pasted['id']} · Editor" in listed.text
        assert listed.text.rstrip().endswith("· with its page (imported)")
        refused = await call(client, "trash_files", project_id=world.general, ids=[pasted["id"]])
        assert refused.error["code"] == "file.not_found"
        assert "scan.png" in (await ok(client, "list_files", project_id=world.general)).text


async def test_get_memory_item_says_which_readable_pages_use_a_file(api: Api, world: World) -> None:
    [shown] = await upload(world.editor.client, world.general, ("shot.png", b"\x89PNG\r\n\x1a\nx"))
    [unused] = await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    [secret] = await upload(world.editor.client, world.general, ("plan.txt", b"plan"))
    open_page = await page(world.editor, world.general, "Release", level_rank=10)
    board = await page(world.admin, world.general, "Board minutes", level_rank=20)
    await store(open_page["id"], shows(shown["attachment_id"], "image"))
    await store(board["id"], shows(shown["attachment_id"]), shows(secret["attachment_id"]))

    async with connect(await token(api, world.editor), structured=False) as client:
        text = (await ok(client, "get_memory_item", id=shown["item"]["id"])).text
        assert f"Used in: {open_page['id']} Release\n" in text
        assert "Board minutes" not in text
        assert (
            "Used in no page you can open."
            in (await ok(client, "get_memory_item", id=unused["item"]["id"])).text
        )
        # A page the reader cannot open leaves no trace: the file looks unused.
        assert (
            "Used in no page you can open."
            in (await ok(client, "get_memory_item", id=secret["item"]["id"])).text
        )
        note = await ok(client, "create_note", project_id=world.general, text="Just a note")
        note_id = note.text.rsplit("syna://memory/", 1)[1].split()[0].strip(").,]")
        assert "Used in" not in (await ok(client, "get_memory_item", id=note_id)).text
    async with connect(await token(api, world.admin), structured=False) as client:
        text = (await ok(client, "get_memory_item", id=shown["item"]["id"])).text
        assert "Release" in text
        assert "Board minutes" in text
