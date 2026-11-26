"""Files in memory: upload, permissions, extraction of each type, limits, retries and lifecycle."""

import io
import json
import os
import sys
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pypdf import PageObject
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.files import extract, isolation, service, tasks
from syna.files.extract import ExtractionState, FileType, extract_text, html_to_text
from syna.files.models import MemoryFile
from syna.memory import service as memory
from syna.storage import tasks as storage_tasks
from syna.storage.models import Attachment

from .conftest import Actor, World
from .documents import PNG, encrypt_pdf, make_docx, make_pdf, make_zip


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


def blobs(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


async def upload(
    actor: Actor,
    project_id: str,
    *files: tuple[str, bytes],
    level_rank: int | None = None,
    content_type: str = "application/octet-stream",
):
    data = {} if level_rank is None else {"level_rank": str(level_rank)}
    return await actor.client.post(
        f"/projects/{project_id}/files",
        files=[("files", (name, content, content_type)) for name, content in files],
        data=data,
    )


async def upload_one(actor: Actor, project_id: str, name: str, content: bytes, **kw) -> dict:
    response = await upload(actor, project_id, (name, content), **kw)
    assert response.status_code == 201, response.text
    [created] = response.json()
    return created


async def extract_all(db: AsyncSession) -> None:
    """Run the extraction job of every queued file, as the worker would."""
    ids = await db.scalars(
        select(MemoryFile.id).where(MemoryFile.extraction_state == ExtractionState.QUEUED)
    )
    for file_id in list(ids):
        await tasks.extract_text.func(file_id=str(file_id))


async def file_of(actor: Actor, item_id: str) -> dict:
    response = await actor.client.get(f"/memory/items/{item_id}/file")
    assert response.status_code == 200, response.text
    return response.json()


def _extract(data: bytes, name: str = "", **limits):
    settings = {"max_bytes": 10 * 2**20, "max_pages": 100, "max_chars": 100_000, **limits}
    return extract_text(data, file_name=name, **settings)


# --- Upload and permissions -------------------------------------------------


async def test_an_editor_uploads_files_and_their_text_becomes_searchable_memory(
    world: World, db: AsyncSession
) -> None:
    response = await upload(
        world.editor,
        world.general,
        ("notes.txt", b"Plain notes about the launch."),
        ("plan.md", b"# Plan\n\n- ship it"),
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert [entry["file_name"] for entry in created] == ["notes.txt", "plan.md"]
    first = created[0]
    assert first["item"]["kind"] == "source"
    assert first["item"]["item_type"] == "file"
    assert first["item"]["source_type"] == "upload"
    assert first["item"]["title"] == "notes.txt"
    assert first["item"]["level_rank"] == 10
    assert first["extraction"]["state"] == "queued"
    assert first["content_type"] == "text/plain"
    jobs = (await db.execute(text("SELECT task_name, queueing_lock FROM procrastinate_jobs"))).all()
    # Besides the default automation rules reacting to the new items.
    tasks = [job.task_name for job in jobs if job.task_name != "automations.run_rule"]
    assert sorted(tasks) == ["files.extract_text"] * 2

    await extract_all(db)

    item = await world.viewer.client.get(f"/memory/items/{first['item']['id']}")
    assert item.status_code == 403 or item.status_code == 404  # level 10 above clearance 0
    item = await world.admin.client.get(f"/memory/items/{first['item']['id']}")
    assert item.json()["body"] == "Plain notes about the launch."
    plan = await file_of(world.editor, created[1]["item"]["id"])
    assert plan["extraction"]["state"] == "done"
    assert plan["file_type"] == "markdown"
    detail = await world.editor.client.get(f"/memory/items/{created[1]['item']['id']}")
    assert detail.json()["body_format"] == "markdown"

    download = await world.admin.client.get(f"/attachments/{first['attachment_id']}/content")
    assert download.content == b"Plain notes about the launch."
    listed = await world.editor.client.get(f"/projects/{world.general}/files")
    assert {entry["name"] for entry in listed.json()["files"]} == {"notes.txt", "plan.md"}


async def test_who_can_upload_and_at_which_level(world: World) -> None:
    viewer = await upload(world.viewer, world.general, ("a.txt", b"x"))
    assert viewer.status_code == 403
    outsider = await upload(world.outsider, world.general, ("a.txt", b"x"))
    assert outsider.status_code == 404
    above = await upload(world.editor, world.general, ("a.txt", b"x"), level_rank=20)
    assert above.status_code == 403
    assert "clearance" in above.json()["detail"]
    missing_level = await upload(world.admin, world.general, ("a.txt", b"x"), level_rank=15)
    assert missing_level.status_code in (404, 422)

    restricted = await upload_one(world.admin, world.general, "r.txt", b"secret", level_rank=20)
    assert restricted["item"]["level_rank"] == 20
    for reader in (world.editor, world.outsider):
        assert (
            await reader.client.get(f"/memory/items/{restricted['item']['id']}/file")
        ).status_code == 404
        content = await reader.client.get(f"/attachments/{restricted['attachment_id']}/content")
        assert content.status_code == 404
    listed = await world.editor.client.get(f"/projects/{world.general}/files")
    assert listed.json() == {"files": [], "next_cursor": None}


async def test_download_follows_the_level_of_the_item(world: World) -> None:
    created = await upload_one(world.admin, world.general, "plan.txt", b"plan")
    url = f"/attachments/{created['attachment_id']}/content"
    assert (await world.editor.client.get(url)).status_code == 200

    raised = await world.admin.client.put(
        f"/memory/items/{created['item']['id']}/level", json={"level_rank": 20}
    )
    assert raised.status_code == 200, raised.text

    assert (await world.editor.client.get(url)).status_code == 404
    assert (await world.admin.client.get(url)).status_code == 200

    lowered = await world.admin.client.put(
        f"/memory/items/{created['item']['id']}/level", json={"level_rank": 10, "lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    assert (await world.editor.client.get(url)).status_code == 200


async def test_an_upload_over_the_limit_is_refused_before_anything_is_stored(
    world: World, monkeypatch: pytest.MonkeyPatch, storage_dir: Path, db: AsyncSession
) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_mb", 1)
    response = await upload(
        world.editor, world.general, ("small.txt", b"ok"), ("big.txt", b"a" * (2**20 + 1))
    )

    assert response.status_code == 413
    assert "big.txt" in response.json()["detail"]
    assert await db.scalar(select(Attachment.id)) is None
    assert blobs(storage_dir) == []


# --- Extraction -------------------------------------------------------------


def test_pdf_text_is_extracted_page_by_page() -> None:
    result = _extract(make_pdf(["First page", "Second (page)"]), "report.pdf")

    assert result.state is ExtractionState.DONE
    assert result.file_type is FileType.PDF
    assert result.page_count == 2
    assert "First page" in result.text
    assert "Second (page)" in result.text


def test_a_pdf_without_text_says_it_may_be_a_scan() -> None:
    result = _extract(make_pdf(["", ""]), "scan.pdf")

    assert result.state is ExtractionState.NO_TEXT
    assert "scan" in result.detail
    assert result.page_count == 2


def test_an_encrypted_pdf_fails_with_a_reason_unless_its_password_is_empty() -> None:
    locked = _extract(encrypt_pdf(make_pdf(["Secret"]), "hunter2"), "locked.pdf")
    assert locked.state is ExtractionState.FAILED
    assert locked.detail == "The PDF is protected by a password"

    open_one = _extract(encrypt_pdf(make_pdf(["Readable"]), ""), "open.pdf")
    assert open_one.state is ExtractionState.DONE
    assert "Readable" in open_one.text


def test_page_and_size_limits() -> None:
    pages = _extract(make_pdf(["a", "b", "c"]), max_pages=2)
    assert pages.state is ExtractionState.TOO_LARGE
    assert pages.page_count == 3
    assert "3 pages" in pages.detail

    size = _extract(b"x" * 2048, "big.txt", max_bytes=1024)
    assert size.state is ExtractionState.TOO_LARGE

    chars = _extract(b"abcdefghij", "a.txt", max_chars=4)
    assert chars.state is ExtractionState.DONE
    assert chars.text == "abcd"
    assert chars.truncated


def test_word_html_csv_and_text() -> None:
    word = _extract(make_docx(), "plan.docx")
    assert word.state is ExtractionState.DONE
    assert word.file_type is FileType.DOCX
    assert word.text.splitlines() == [
        "Quarterly plan",
        "We ship the importer in March.",
        "Owner | Task",
        "Ada | Parser",
        "Closing words.",
    ]

    page = (
        b"<html><head><title>t</title><style>p{}</style></head><body><h1>Hi</h1>"
        b"<p>One &amp; two</p><script>alert(1)</script><ul><li>a</li><li>b</li></ul></body></html>"
    )
    html = _extract(page, "page.html")
    assert html.file_type is FileType.HTML
    assert html.text == "Hi\nOne & two\na\nb"
    assert html_to_text("<div>a<br>b</div>") == "a\nb"

    table = _extract(b'name,role\n"Ada, L.",engineer\nBob,"multi\nline"\n', "people.csv")
    assert table.file_type is FileType.CSV
    assert table.text == "name | role\nAda, L. | engineer\nBob | multi\nline"

    latin = _extract("Caffè lungo".encode("cp1252"), "menu.txt")
    assert latin.text == "Caffè lungo"
    utf16 = _extract("Grüße".encode("utf-16"), "hello.txt")
    assert utf16.text == "Grüße"


@pytest.mark.parametrize(
    ("html", "visible"),
    [
        (
            "<head><title>Skip title</title><meta charset='utf-8'><h1>Visible heading</h1>",
            "Visible heading",
        ),
        ("<head><style>skip</style>Visible text", "Visible text"),
        ("<ul><li hidden>Skip this<li>Visible item</ul>", "Visible item"),
        ("<ul><li hidden><ul><li>Skip this</ul><li>Visible item</ul>", "Visible item"),
        ("<p aria-hidden='TRUE'>Skip this <span><div>Visible block</div>", "Visible block"),
        ("<section><aside hidden>Skip this</section><p>Visible block</p>", "Visible block"),
        ("<table><tr><td hidden>Skip this<td>Visible cell</table>", "Visible cell"),
        ("<div hidden/>Skip this</div><p>Visible block</p>", "Visible block"),
        (
            "<p style='color: red; DISPLAY: /* hint */ none !important'>Skip</p><p>Visible</p>",
            "Visible",
        ),
        (
            "<p style='color:red; visibility: hidden'>Skip</p><p aria-hidden='false'>Visible</p>",
            "Visible",
        ),
        ("<template><template>Skip</template><p>Skip</p></template><p>Visible</p>", "Visible"),
        (
            "<noscript><div>Skip</div></noscript><script>skip</script><style>skip</style><p>Visible</p>",
            "Visible",
        ),
        (
            "<p aria-hidden='true'><span aria-hidden='false'>Skip</span></p><p>Visible</p>",
            "Visible",
        ),
    ],
)
def test_html_text_handles_implicit_closes_and_hidden_content(html: str, visible: str) -> None:
    assert html_to_text(html) == visible


def test_the_type_comes_from_the_content_not_the_name() -> None:
    disguised_text = _extract(b"Just words in a file named like a PDF.", "report.pdf")
    assert disguised_text.file_type is FileType.TEXT
    assert disguised_text.state is ExtractionState.DONE

    disguised_pdf = _extract(make_pdf(["Real PDF"]), "notes.txt")
    assert disguised_pdf.file_type is FileType.PDF
    assert "Real PDF" in disguised_pdf.text

    image = _extract(PNG, "plan.docx")
    assert image.file_type is FileType.IMAGE
    assert image.state is ExtractionState.UNSUPPORTED

    archive = _extract(make_zip({"a.txt": "x"}), "plan.docx")
    assert archive.state is ExtractionState.UNSUPPORTED

    damaged = _extract(b"%PDF-1.4\nnot really a pdf", "broken.pdf")
    assert damaged.state is ExtractionState.FAILED
    assert "damaged" in damaged.detail


def test_a_word_file_that_unpacks_into_a_bomb_is_not_opened() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", b"a" * (20 * 2**20))

    result = _extract(out.getvalue(), "bomb.docx", max_bytes=50 * 2**20)

    assert result.state is ExtractionState.FAILED
    assert "suspiciously" in result.detail


def test_pdf_extraction_stops_once_it_has_enough_text(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    extract_page = PageObject.extract_text

    def counting(page, *args, **kwargs):
        calls.append(page)
        return extract_page(page, *args, **kwargs)

    monkeypatch.setattr(PageObject, "extract_text", counting)
    result = _extract(make_pdf(["word " * 200] * 50), "long.pdf", max_chars=100)

    assert result.state is ExtractionState.DONE
    assert result.truncated
    assert len(result.text) == 100
    assert len(calls) == 1


def test_html_csv_and_text_stop_once_they_have_enough_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fed = []
    feed = extract._HtmlText.feed

    def counting(parser, data):
        fed.append(len(data))
        return feed(parser, data)

    monkeypatch.setattr(extract._HtmlText, "feed", counting)
    page = b"<html><body>" + b"<p>Some words here</p>" * 100_000 + b"</body></html>"
    html = _extract(page, "page.html", max_chars=100)
    assert html.truncated
    assert html.text.startswith("Some words here")
    assert sum(fed) < len(page) // 10

    table = _extract(b"a,b\n" * 100_000, "big.csv", max_chars=100)
    assert table.truncated
    assert len(table.text) == 100

    decoded = []
    decode = extract.decode
    monkeypatch.setattr(extract, "decode", lambda data: decoded.append(len(data)) or decode(data))
    text = _extract("é".encode() * 500_000, "big.txt", max_chars=100)
    assert text.text == "é" * 100
    assert text.truncated
    assert max(decoded) < 1000


def test_word_parts_are_bounded_before_they_are_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "DOCX_MAX_XML_BYTES", 1000)
    large = _extract(make_docx(), "plan.docx")
    assert large.state is ExtractionState.TOO_LARGE

    parts = io.BytesIO()
    with zipfile.ZipFile(parts, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
        for index in range(extract.DOCX_MAX_ENTRIES + 1):
            archive.writestr(f"word/d{index}/", "")
    data = parts.getvalue()

    def refuse(*args, **kwargs):
        raise AssertionError("the file was opened")

    monkeypatch.setattr(extract.zipfile, "ZipFile", refuse)
    many = _extract(data, "parts.docx", max_bytes=50 * 2**20)
    assert many.state is ExtractionState.FAILED
    assert many.detail == "The Word file contains too many parts"


async def test_an_extraction_that_takes_too_long_is_stopped(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await upload_one(world.editor, world.general, "report.pdf", make_pdf(["Hello"]))
    monkeypatch.setattr(get_settings(), "extract_timeout_seconds", 0.01)
    await extract_all(db)

    found = await file_of(world.editor, created["item"]["id"])
    assert found["extraction"]["state"] == "too_large"
    assert found["extraction"]["detail"] == (
        "Extracting the text took too long: the file is too complex"
    )

    monkeypatch.setattr(get_settings(), "extract_timeout_seconds", 60)
    retried = await world.editor.client.post(
        f"/memory/items/{created['item']['id']}/file/extraction"
    )
    assert retried.status_code == 200, retried.text
    await extract_all(db)
    found = await file_of(world.editor, created["item"]["id"])
    assert found["extraction"]["state"] == "done"


TOO_MUCH_MEMORY = "Extracting the text needs too much memory: the file is too complex"


async def extract_in_child(data: bytes, file_name: str, *, memory_bytes: int):
    return await isolation.extract_isolated(
        data,
        file_name=file_name,
        file_type=FileType.TEXT,
        max_bytes=2**20,
        max_pages=10,
        max_chars=10_000,
        timeout_seconds=30,
        memory_bytes=memory_bytes,
    )


async def test_an_extraction_over_the_memory_limit_is_stopped_on_this_system() -> None:
    small = await extract_in_child(b"Hello there", "note.txt", memory_bytes=2**20)

    assert small.state is ExtractionState.TOO_LARGE
    assert small.detail == TOO_MUCH_MEMORY
    within = await extract_in_child(b"Hello there", "note.txt", memory_bytes=1024 * 2**20)
    assert (within.state, within.text) == (ExtractionState.DONE, "Hello there")


async def test_a_child_allocating_past_the_limit_is_killed_by_the_parent() -> None:
    # A stand-in for a parser: it sets no limit of its own, allocates, then waits.
    allocate = "import sys, time; sys.stdin.buffer.read(); x = b'x' * 2**28; time.sleep(30)"

    result = await isolation.run_child(
        [sys.executable, "-I", "-c", allocate],
        b"",
        file_type=FileType.TEXT,
        timeout_seconds=20,
        memory_bytes=64 * 2**20,
    )

    assert (result.state, result.detail) == (ExtractionState.TOO_LARGE, TOO_MUCH_MEMORY)


async def test_the_child_inherits_no_secrets_and_works_in_a_directory_of_its_own() -> None:
    report = (
        "import json, os, sys; sys.stdin.buffer.read(); "
        "json.dump({'state': 'done', 'file_type': 'text', "
        "'text': json.dumps({'env': sorted(os.environ), 'cwd': os.getcwd()})}, sys.stdout)"
    )

    result = await isolation.run_child(
        [sys.executable, "-I", "-c", report],
        b"",
        file_type=FileType.TEXT,
        timeout_seconds=20,
        memory_bytes=1024 * 2**20,
    )

    seen = json.loads(result.text)
    assert "SYNA_DATABASE_URL" in os.environ
    assert not [name for name in seen["env"] if name.startswith("SYNA_")]
    assert seen["cwd"] != os.getcwd()
    assert removed(seen["cwd"])


def removed(directory: str) -> bool:
    return not Path(directory).exists()


async def test_types_without_text_are_stored_and_found_by_name(
    world: World, db: AsyncSession
) -> None:
    created = await upload_one(
        world.editor, world.general, "diagram.docx", PNG, content_type="application/msword"
    )
    assert created["content_type"] == "image/png"
    await extract_all(db)

    found = await file_of(world.editor, created["item"]["id"])
    assert found["extraction"]["state"] == "unsupported"
    assert found["extraction"]["detail"] == "Text cannot be extracted from this type of file"
    assert found["item"]["title"] == "diagram.docx"
    download = await world.editor.client.get(f"/attachments/{created['attachment_id']}/content")
    assert download.content == PNG


async def test_extraction_over_the_size_limit_is_reported(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "extract_max_mb", 1)
    created = await upload_one(world.editor, world.general, "huge.txt", b"a" * (2**20 + 10))
    await extract_all(db)

    found = await file_of(world.editor, created["item"]["id"])
    assert found["extraction"]["state"] == "too_large"
    assert found["extraction"]["detail"] == "Text is extracted from files up to 1 MB"


# --- State machine ----------------------------------------------------------


async def test_failed_extraction_can_be_retried_and_a_job_runs_once(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await upload_one(world.editor, world.general, "notes.txt", b"First version")
    item_id = created["item"]["id"]
    retry_url = f"/memory/items/{item_id}/file/extraction"
    assert (await world.editor.client.post(retry_url)).status_code == 409  # still queued

    monkeypatch.setattr(get_settings(), "extract_max_mb", 1)
    monkeypatch.setattr(get_settings(), "extract_max_chars", 5)
    file_id = await db.scalar(select(MemoryFile.id))
    assert await service.run_extraction(db, file_id) is ExtractionState.DONE
    await db.commit()
    # A second run of the same job changes nothing.
    assert await service.run_extraction(db, file_id) is None
    await db.commit()
    found = await file_of(world.editor, item_id)
    assert found["extraction"]["truncated"] is True
    assert found["extraction"]["finished_at"] is not None

    assert (await world.viewer.client.post(retry_url)).status_code in (403, 404)
    retried = await world.editor.client.post(retry_url)
    assert retried.status_code == 200, retried.text
    assert retried.json()["extraction"]["state"] == "queued"
    assert retried.json()["extraction"]["detail"] is None
    monkeypatch.setattr(get_settings(), "extract_max_chars", 1000)
    await extract_all(db)
    found = await file_of(world.editor, item_id)
    assert found["extraction"]["state"] == "done"
    assert found["extraction"]["truncated"] is False
    detail = await world.editor.client.get(f"/memory/items/{item_id}")
    assert detail.json()["body"] == "First version"


async def test_a_missing_blob_fails_with_a_reason(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    created = await upload_one(world.editor, world.general, "notes.txt", b"text")
    for path in blobs(storage_dir):
        path.unlink()
    await extract_all(db)

    found = await file_of(world.editor, created["item"]["id"])
    assert found["extraction"]["state"] == "failed"
    assert found["extraction"]["detail"] == "The stored file is missing"


async def test_the_sweeper_queues_again_what_waited_too_long(
    world: World, db: AsyncSession
) -> None:
    await upload_one(world.editor, world.general, "old.txt", b"old")
    await upload_one(world.editor, world.general, "new.txt", b"new")
    old_id = await db.scalar(
        select(MemoryFile.id)
        .join(Attachment, Attachment.id == MemoryFile.attachment_id)
        .where(Attachment.file_name == "old.txt")
    )
    await db.execute(
        update(MemoryFile)
        .where(MemoryFile.id == old_id)
        .values(extraction_requested_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    assert await service.stale_extractions(db) == [old_id]
    await db.rollback()
    await tasks.sweep_extractions.func()
    jobs = (await db.execute(text("SELECT args FROM procrastinate_jobs"))).all()
    assert [job.args["file_id"] for job in jobs] == [str(old_id)]


# --- Lifecycle --------------------------------------------------------------


async def test_trash_restore_and_purge_carry_the_attachment(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    created = await upload_one(world.editor, world.general, "notes.txt", b"keep me")
    item_id, url = created["item"]["id"], f"/attachments/{created['attachment_id']}/content"

    assert (await world.editor.client.delete(f"/memory/items/{item_id}")).status_code == 204
    assert (await world.editor.client.get(url)).status_code == 404
    restored = await world.editor.client.post(f"/memory/items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    assert (await world.editor.client.get(url)).status_code == 200

    async with db.begin():
        await memory.purge_item(db, uuid.UUID(item_id))
    assert await db.scalar(select(MemoryFile.id)) is None
    # The attachment is hidden at once and deleted by the purge job, blob first.
    assert (await world.editor.client.get(url)).status_code == 404
    [job] = (
        await db.execute(
            text("SELECT args FROM procrastinate_jobs WHERE task_name = 'storage.purge'")
        )
    ).all()
    assert len(blobs(storage_dir)) == 1
    await db.rollback()
    await storage_tasks.purge.func(**job.args)
    assert await db.scalar(select(Attachment.id)) is None
    assert blobs(storage_dir) == []


async def test_extraction_waits_without_opening_the_blob_until_restore(
    world: World, db: AsyncSession, monkeypatch
) -> None:
    from .automation_support import waiting_jobs

    await upload_one(world.editor, world.general, "meeting.txt", b"Meeting")
    file_id = await db.scalar(select(MemoryFile.id))
    path = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(path, json={"name": "General"})).is_success
    with monkeypatch.context() as patch:
        patch.setattr(service, "_read", lambda _: pytest.fail("opened an inactive blob"))
        assert await service.run_extraction(db, file_id) is None
    assert (await db.get_one(MemoryFile, file_id)).extraction_state is ExtractionState.QUEUED
    await db.execute(text("DELETE FROM procrastinate_jobs WHERE task_name='files.extract_text'"))
    await db.commit()
    assert (await world.owner.client.post(f"{path}/restore")).is_success
    [job] = await waiting_jobs("files.extract_text")
    assert job["args"]["file_id"] == str(file_id)
    assert await service.run_extraction(db, file_id) is ExtractionState.DONE
    await db.commit()
