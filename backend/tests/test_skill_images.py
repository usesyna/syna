"""Small images in skills: checked by their bytes, stored as base64, digested, zipped, served
and synced as the bytes they are."""

import base64
import hashlib
import io
import os
import zipfile

import pytest
from PIL import Image
from sqlalchemy import select

from syna.claude_code import hook_client
from syna.db import SessionLocal
from syna.skills import content, importing
from syna.skills.models import SkillDraftFile

from .conftest import Api, World
from .mcp_support import connect, ok
from .migration_support import run_migration
from .test_claude_code import api as api
from .test_claude_code import credential
from .test_mcp import token
from .test_mcp_skills import request, root
from .test_skill_import import import_draft, import_new, make_zip, skill_zip
from .test_skill_sync import HOOK, skills_token
from .test_skills import create, propose, publish, review, save

PNG = b"\x89PNG\r\n\x1a\n"


def picture(kind: str, side: int = 8, *, noise: bool = False) -> bytes:
    """A real image of that Pillow format, of random pixels when ``noise``."""
    pixels = os.urandom(side * side * 3) if noise else b"\x80" * (side * side * 3)
    output = io.BytesIO()
    Image.frombytes("RGB", (side, side), pixels).save(output, format=kind)
    return output.getvalue()


# A logo as a real skill has it: about 256 KB that do not compress.
LOGO = picture("PNG", 296, noise=True)
assert 250 * 1024 < len(LOGO) < content.MAX_IMAGE_BYTES


def uri(data: bytes, mime: str = "image/png") -> str:
    """An image as the API shows it."""
    return content.data_uri(mime, data)


def held(data: bytes, mime: str = "image/png") -> str:
    """An image as a snapshot holds it."""
    return content.image_text(mime, data)


def test_images_are_checked_by_their_bytes() -> None:
    content.check_file("assets/logo.png", held(LOGO))
    for path, data, mime in (
        ("a.jpg", picture("JPEG"), "image/jpeg"),
        ("a.jpeg", picture("JPEG"), "image/jpeg"),
        ("a.gif", picture("GIF"), "image/gif"),
        ("a.webp", picture("WEBP"), "image/webp"),
    ):
        content.check_file(path, held(data, mime))
        assert content.check_image(path, data) == held(data, mime)
    assert content.sha256(held(LOGO)) == hashlib.sha256(LOGO).hexdigest()
    assert content.size_of(held(LOGO)) == len(LOGO)

    refused = (
        # Text in an image's name, or bytes that are not that image.
        ("logo.png", "not an image"),
        ("logo.png", held(picture("GIF"))),
        # The right first bytes, then nothing an image viewer reads.
        ("logo.png", held(PNG + os.urandom(2048))),
        ("logo.jpg", held(b"\xff\xd8\xff\xe0" + b"j" * 10, "image/jpeg")),
        ("logo.webp", held(b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp")),
        # A type other than the extension's.
        ("logo.png", held(LOGO[:100], "image/jpeg")),
        ("logo.jpg", held(LOGO[:100])),
        # Base64 with another form than the canonical one is not an image.
        ("logo.png", "data:image/png;base64," + base64.b64encode(LOGO[:99]).decode() + "\n"),
        # As an API sends it, a data URI is an image only once read as one.
        ("logo.png", uri(LOGO)),
    )
    for path, text in refused:
        with pytest.raises(content.ContentError) as error:
            content.check_file(path, text)
        assert error.value.code == "skill.image_invalid", path
    # An image in the name of a text file, or of another binary, stays refused.
    for path in ("notes.txt", "tool.bin"):
        with pytest.raises(content.ContentError) as error:
            content.check_file(path, held(LOGO[:100]))
        assert error.value.code in ("skill.image_invalid", "skill.file_type_not_allowed")
    with pytest.raises(content.ContentError) as error:
        content.check_image("a.svgz", PNG)
    assert error.value.code == "skill.file_type_not_allowed"

    small = picture("PNG")
    largest = small + b"\x00" * (content.MAX_IMAGE_BYTES - len(small))
    content.check_file("big.png", held(largest))
    with pytest.raises(content.ContentError) as error:
        content.check_file("big.png", held(largest + b"\x00"))
    assert (error.value.code, error.value.status) == ("skill.file_too_large", 413)
    assert error.value.params["limit"] == content.MAX_IMAGE_BYTES
    # Text keeps its own limit.
    with pytest.raises(content.ContentError) as error:
        content.check_file("notes.md", "x" * (content.MAX_FILE_BYTES + 1))
    assert error.value.code == "skill.file_too_large"

    change = content.file_change("logo.png", held(LOGO[:100]), held(LOGO[:200]))
    assert (change.binary, change.diff, change.added, change.removed) == (True, "", 0, 0)
    assert (change.mime_type, change.size, change.old_size) == ("image/png", 200, 100)
    assert change.sha256 == hashlib.sha256(LOGO[:200]).hexdigest()
    assert not content.is_script("scripts/logo.png", held(LOGO[:100]))


def test_a_zip_reads_images_as_bytes_and_skips_what_tools_leave() -> None:
    data = make_zip(
        skill_zip(
            **{
                "assets/logo-512.png": LOGO,
                "scripts/__pycache__/check.cpython-312.pyc": b"\x00pyc",
                "scripts/old.pyc": b"\x00",
                "scripts/old.pyo": b"\x00",
                ".DS_Store": b"\x00\x01",
            }
        ),
        folder="release-notes/",
    )
    imported = importing.read_archive(data, new_skill=True)
    assert imported.files["assets/logo-512.png"] == held(LOGO)
    assert sorted(imported.skipped) == [
        "release-notes/.DS_Store",
        "release-notes/scripts/__pycache__/check.cpython-312.pyc",
        "release-notes/scripts/old.pyc",
        "release-notes/scripts/old.pyo",
    ]

    for fake in (b"just text", PNG + os.urandom(1024)):
        archive = make_zip(skill_zip(**{"assets/logo.png": fake}))
        with pytest.raises(importing.ArchiveError) as raised:
            importing.read_archive(archive, new_skill=True)
        assert [(p.code, p.path) for p in raised.value.problems] == [
            ("skill.image_invalid", "assets/logo.png")
        ]
    big = make_zip(skill_zip(**{"big.png": PNG + b"\x00" * content.MAX_IMAGE_BYTES}))
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(big, new_skill=True)
    assert [(p.code, p.params.get("limit")) for p in raised.value.problems] == [
        ("skill.file_too_large", content.MAX_IMAGE_BYTES)
    ]
    # Another binary is still refused.
    other = make_zip(skill_zip(**{"tool.dat": b"\x00\x01\x02"}))
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(other, new_skill=True)
    assert [p.code for p in raised.value.problems] == ["skill.file_type_not_allowed"]


async def test_an_image_travels_every_way_a_skill_does(api: Api, world: World) -> None:
    data = make_zip(
        skill_zip(**{"assets/logo-512.png": LOGO, "scripts/__pycache__/x.pyc": b"\x00"}),
        folder="release-notes/",
    )
    created = await import_new(world.editor, world.general, data)
    assert created.status_code == 201, created.text
    skill = created.json()
    assert skill["skipped"] == ["release-notes/scripts/__pycache__/x.pyc"]
    [logo] = [f for f in skill["files"] if f["path"] == "assets/logo-512.png"]
    assert logo["content"] == uri(LOGO)
    assert (logo["binary"], logo["mime_type"], logo["size"]) == (True, "image/png", len(LOGO))
    assert logo["sha256"] == hashlib.sha256(LOGO).hexdigest()
    [change] = [c for c in skill["file_changes"] if c["path"] == "assets/logo-512.png"]
    assert (change["binary"], change["diff"], change["size"]) == (True, "", len(LOGO))

    # Stored as its base64, with its encoding; the digest is of the bytes.
    async with SessionLocal() as session:
        row = await session.scalar(
            select(SkillDraftFile).where(
                SkillDraftFile.skill_id == skill["id"],
                SkillDraftFile.path == "assets/logo-512.png",
            )
        )
        assert row is not None
        assert (row.encoding, row.stored_content) == ("base64", base64.b64encode(LOGO).decode())
        assert (row.sha256, row.size) == (hashlib.sha256(LOGO).hexdigest(), len(LOGO))

    # A save that sends the image back as it came changes nothing.
    unchanged = await save(
        world.editor, skill, put_files=[{"path": logo["path"], "content": logo["content"]}]
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["draft_revision"] == skill["draft_revision"]
    fake = await save(world.editor, skill, put_files=[{"path": "a.png", "content": "text"}])
    assert (fake.status_code, fake.json()["code"]) == (422, "skill.image_invalid")

    # The review shows the image itself, from the exact content proposed.
    proposed = await propose(world.editor, skill)
    [reviewed] = [f for f in (await review(world.admin, proposed))["files"] if f["binary"]]
    assert (reviewed["path"], reviewed["image"], reviewed["old_image"]) == (
        "assets/logo-512.png",
        uri(LOGO),
        None,
    )
    assert (reviewed["mime_type"], reviewed["size"], reviewed["diff"]) == (
        "image/png",
        len(LOGO),
        "",
    )
    await world.editor.client.post(f"/skill-versions/{proposed['id']}/withdraw")

    version = await publish(world.editor, world.admin, skill)

    # The zip a person downloads holds the bytes, and imports back unchanged.
    download = await world.editor.client.get(f"/skill-versions/{version['id']}/download")
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert archive.read(f"{skill['slug']}/assets/logo-512.png") == LOGO
    again = await import_draft(world.editor, skill["id"], download.content)
    assert again.status_code == 200, again.text
    assert again.json()["has_unproposed_changes"] is False

    # MCP: the image is a blob of its bytes, with the digest and size of the listing.
    base = root(world.general, skill)
    async with connect(await token(api, world.editor)) as client:
        [entry] = (await request(client, "skills/list"))["skills"]
        [listed] = [r for r in entry["resources"] if r["uri"].endswith("logo-512.png")]
        assert listed["digest"] == "sha256:" + hashlib.sha256(LOGO).hexdigest()
        assert (listed["size"], listed["mimeType"]) == (len(LOGO), "image/png")
        [part] = (await client.read_resource(f"{base}/assets/logo-512.png")).contents
        assert part.mime_type == "image/png"
        assert base64.b64decode(part.blob) == LOGO
        [md] = (await client.read_resource(f"{base}/SKILL.md")).contents
        assert md.mime_type == "text/markdown"
        assert md.text.startswith("---")
        read = await ok(client, "get_skill", name=skill["slug"])
        assert f"- assets/logo-512.png ({len(LOGO)} bytes, image/png)" in read.text
        assert base64.b64encode(LOGO).decode()[:40] not in read.text
        image = await ok(client, "get_skill", name=skill["slug"], path="assets/logo-512.png")
        assert "is an image (image/png" in image.text
        assert base64.b64encode(LOGO).decode()[:40] not in image.text

    # Claude Code: the sync helper writes the bytes its manifest pins.
    hook = credential(api, await skills_token(api, world))
    [synced] = (await hook.get(HOOK)).json()
    files = await hook.get(
        f"{HOOK}/{skill['id']}/files", params={"content_hash": synced["content_hash"]}
    )
    [sent] = [f for f in files.json()["files"] if f["path"] == "assets/logo-512.png"]
    assert sent["encoding"] == "base64"
    approved = hook_client.approved_state(synced)["files"]
    original = hook_client.request
    hook_client.request = lambda *args: files.json()
    try:
        written = hook_client.fetch_skill_files(synced, approved)
    finally:
        hook_client.request = original
    assert written["assets/logo-512.png"] == LOGO


async def test_the_encoding_downgrade_refuses_while_images_are_stored(world: World) -> None:
    skill = await create(
        world.editor,
        world.general,
        files=[{"path": "notes.md", "content": "Text"}, {"path": "logo.png", "content": uri(LOGO)}],
    )
    with pytest.raises(RuntimeError, match="holds images"):
        await run_migration("4d8e2a6c1f93", downgrade=True)
    async with SessionLocal() as session:
        rows = await session.scalars(
            select(SkillDraftFile).where(SkillDraftFile.skill_id == skill["id"])
        )
        assert sorted((row.path, row.encoding) for row in rows) == [
            ("logo.png", "base64"),
            ("notes.md", "text"),
        ]
    # Without images, text keeps its rows both ways.
    saved = await save(world.editor, skill, delete_paths=["logo.png"])
    assert saved.status_code == 200, saved.text
    await run_migration("4d8e2a6c1f93", downgrade=True)
    try:
        async with SessionLocal() as session:
            rows = await session.execute(
                select(SkillDraftFile.path).where(SkillDraftFile.skill_id == skill["id"])
            )
            assert sorted(rows.scalars()) == ["notes.md"]
    finally:
        await run_migration("4d8e2a6c1f93")
    async with SessionLocal() as session:
        [row] = await session.scalars(
            select(SkillDraftFile).where(SkillDraftFile.skill_id == skill["id"])
        )
        assert (row.path, row.encoding, row.content) == ("notes.md", "text", "Text")


async def test_text_that_reads_like_a_data_uri_stays_text(api: Api, world: World) -> None:
    text = uri(picture("PNG"))
    skill = await create(
        world.editor, world.general, files=[{"path": "notes.txt", "content": text}]
    )
    [notes] = [f for f in skill["files"] if f["path"] == "notes.txt"]
    assert (notes["binary"], notes["content"]) == (False, text)
    assert notes["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    marked = await save(
        world.editor, skill, put_files=[{"path": "x.txt", "content": content.IMAGE_MARK + "hello"}]
    )
    assert (marked.status_code, marked.json()["code"]) == (422, "skill.file_type_not_allowed")

    await publish(world.editor, world.admin, skill)
    base = root(world.general, skill)
    async with connect(await token(api, world.editor)) as client:
        [entry] = (await request(client, "skills/list"))["skills"]
        [listed] = [r for r in entry["resources"] if r["uri"].endswith("notes.txt")]
        [part] = (await client.read_resource(f"{base}/notes.txt")).contents
        assert part.text == text
        assert listed["digest"] == "sha256:" + hashlib.sha256(part.text.encode()).hexdigest()


async def test_old_text_under_an_image_name_does_not_block_other_changes(world: World) -> None:
    skill = await create(world.editor, world.general)
    async with SessionLocal() as session:
        session.add(
            SkillDraftFile(
                skill_id=skill["id"],
                path="legacy.png",
                content="kept from before",
                sha256=hashlib.sha256(b"kept from before").hexdigest(),
                size=16,
            )
        )
        await session.commit()
    saved = await save(world.editor, skill, body="Changed instructions.\n")
    assert saved.status_code == 200, saved.text
    [legacy] = [f for f in saved.json()["files"] if f["path"] == "legacy.png"]
    assert (legacy["binary"], legacy["content"]) == (False, "kept from before")
    copied = await world.editor.client.post(
        f"/skills/{skill['id']}/duplicate", json={"project_id": world.general}
    )
    assert copied.status_code in (200, 201), copied.text
    # Written again, it has to be the image its name says.
    rewritten = await save(world.editor, skill, put_files=[{"path": "legacy.png", "content": "x"}])
    assert (rewritten.status_code, rewritten.json()["code"]) == (422, "skill.image_invalid")
