"""The text of PDF and Word files, read by the core."""

import pytest
from drive_fakes import (
    DRIVE,
    FOLDER,
    OLD_WORD,
    PDF,
    ROOT,
    WORD,
    XLSX,
    Reader,
    changed,
    changes,
    children,
    connect,
    cursor,
    download,
    drive,
    export,
    file,
    folder,
    paths,
    removed,
)
from syna_connector_google_drive import connector as module
from syna_connector_google_drive.connector import _digest
from syna_connector_sdk import FileText
from syna_connector_sdk.testing import MockSource

POLICIES = "1PoliciesFolder"
POLICIES_FOLDER = folder(POLICIES, "Policies")


def holding(*files: dict) -> MockSource:
    source = drive()
    children(source, ROOT, list(files))
    changes(source, "start-1", [])
    return source


def refusal(reason: str) -> dict:
    return {
        "status": 403,
        "json": {"error": {"code": 403, "errors": [{"reason": reason}]}},
    }


async def test_pdf_and_word_files_are_imported_with_their_text():
    source = holding(
        file("1Contract", "Contract.pdf", PDF, size="20"),
        file("1Offer", "Offer.docx", WORD),
        file("1Budget", "Budget.xlsx", XLSX),
    )
    download(source, "1Contract", "The contract ends in May.")
    download(source, "1Offer", "The offer is 900 euros.")
    result = await connect(source, files=Reader()).pull()

    contract, offer, budget = result.upserts
    assert (contract.body, contract.metadata["content"]) == ("The contract ends in May.", "full")
    assert offer.body == "The offer is 900 euros."
    assert budget.metadata["content"] == "not_imported"
    assert result.cursor["documents"] is True
    request = next(r for r in source.requests if r.url.path.endswith("/1Contract"))
    assert request.headers["Range"] == "bytes=0-1000"


@pytest.mark.parametrize("state", ["failed", "no_text", "unsupported", "too_large"])
async def test_a_file_that_gives_no_text_says_why(state):
    source = holding(file("1Scan", "Scan.pdf", PDF))
    download(source, "1Scan", "%PDF")
    reader = Reader(Scan=FileText(state, detail="The PDF is protected by a password"))
    (item,) = (await connect(source, files=reader).pull()).upserts
    assert item.metadata["content"] == state
    assert item.body == (
        "PDF file in Google Drive. The PDF is protected by a password. "
        "Open it in Google Drive to read it."
    )


async def test_a_long_document_says_that_only_its_beginning_was_read():
    source = holding(file("1Long", "Long.pdf", PDF))
    download(source, "1Long", "start")
    reader = Reader(Long=FileText("done", "start", truncated=True))
    (item,) = (await connect(source, files=reader).pull()).upserts
    assert item.metadata["content"] == "truncated"
    assert item.body.startswith("start\n\n[Truncated:")


async def test_a_document_with_scanned_pages_says_that_they_are_missing():
    source = holding(file("1Mixed", "Mixed.pdf", PDF))
    download(source, "1Mixed", "start")
    reader = Reader(Mixed=FileText("done", "Written page", detail="1 of its pages are scans"))
    (item,) = (await connect(source, files=reader).pull()).upserts
    assert item.metadata["content"] == "full"
    assert item.body == "Written page\n\n[1 of its pages are scans.]"


async def test_a_file_over_the_limit_is_not_downloaded():
    source = holding(file("1Huge", "Huge.pdf", PDF, size=str(5 * 2**20)))
    reader = Reader()
    reader.max_bytes = 2**20
    (item,) = (await connect(source, files=reader).pull()).upserts
    assert item.metadata["content"] == "too_large"
    assert "larger than 1 MB" in item.body
    assert reader.read_files == []


async def test_an_empty_file_and_the_old_word_format_say_so():
    source = holding(file("1Empty", "Empty.pdf", PDF, size="0"), file("1Old", "Old.doc", OLD_WORD))
    download(source, "1Empty", status=416, text="")
    empty, old = (await connect(source, files=Reader()).pull()).upserts
    assert (empty.metadata["content"], "is empty" in empty.body) == ("no_text", True)
    assert (old.metadata["content"], ".docx" in old.body) == ("unsupported", True)


@pytest.mark.parametrize(
    ("reason", "state"),
    [
        ("cannotDownloadFile", "not_allowed"),
        ("cannotDownloadAbusiveFile", "flagged"),
        ("downloadQuotaExceeded", "busy"),
    ],
)
async def test_a_file_google_refuses_does_not_stop_the_sync(reason, state):
    source = holding(file("1No", "No.pdf", PDF), file("1Yes", "Yes.pdf", PDF))
    download(source, "1No", **refusal(reason))
    download(source, "1Yes", "yes")
    refused, read = (await connect(source, files=Reader()).pull()).upserts
    assert refused.metadata["content"] == state
    assert read.body == "yes"


async def test_changed_and_removed_documents_follow():
    source = drive()
    position = {**cursor(), "documents": True}
    changes(source, "t1", [changed(file("1A", "A.pdf", PDF)), removed("1B")], new_start="t2")
    download(source, "1A", "version two")
    result = await connect(source, files=Reader()).pull(position)
    assert [item.body for item in result.upserts] == ["version two"]
    assert result.deletes == ["1B"]
    assert paths(source, "/files") == []


# --- Files imported by name before their text was read ---------------------------


def documents(source: MockSource, folder_id: str, files: list[dict]) -> None:
    types = " or ".join(f"mimeType = '{kind}'" for kind in (FOLDER, PDF, WORD, OLD_WORD))
    query = f"'{folder_id}' in parents and trashed = false and ({types})"
    source.add("GET", f"{DRIVE}/files", params={"q": query}, json={"files": files})


async def test_documents_imported_by_name_are_read_once_without_a_full_import():
    source = drive()
    renamed = folder(POLICIES, "Company policies")
    new = folder("1NewFolder00", "New")
    documents(source, ROOT, [renamed, new, file("1A", "A.pdf", PDF)])
    documents(source, POLICIES, [file("1B", "B.docx", WORD, parent=POLICIES)])
    download(source, "1A", "text a")
    download(source, "1B", "text b")
    changes(source, "t1", [], new_start="t2")
    position = cursor(**{POLICIES: _digest(POLICIES_FOLDER)})

    result = await connect(source, files=Reader()).pull(position)

    assert [item.body for item in result.upserts] == ["text a", "text b"]
    # The change log still reports the renamed folder and the new one.
    assert result.cursor["folders"] == position["folders"]
    assert paths(source, "/changes/startPageToken") == []

    again = drive()
    changes(again, "t2", [])
    assert (await connect(again, files=Reader()).pull(result.cursor)).upserts == []


async def test_without_a_reader_nothing_is_listed_again_and_they_are_read_later():
    source = drive()
    changes(source, "t1", [])
    result = await connect(source).pull(cursor())
    assert "documents" not in result.cursor
    assert paths(source, "/files") == []


# --- Slow pages ------------------------------------------------------------------


@pytest.fixture
def slow(monkeypatch):
    """Every file takes longer than the time between two saves."""
    monkeypatch.setattr(module, "SAVE_EVERY", 0.0)


async def test_a_slow_page_of_a_listing_is_resumed_where_it_stopped(slow):
    source = holding(file("1A", "A.pdf", PDF), file("1B", "B.pdf", PDF))
    download(source, "1A", "a")
    download(source, "1B", "b")
    result = await connect(source, files=Reader()).pull()
    first = result.checkpoints[0]
    assert first["walk"]["done"] == ["1A"]
    assert "walk" not in result.cursor

    resumed = await connect(source, files=Reader()).pull(first)
    assert [item.external_id for item in resumed.upserts] == ["1B"]


async def test_a_slow_page_of_changes_is_resumed_where_it_stopped(slow):
    source = drive()
    entries = [
        {**changed(file("1A", "A.pdf", PDF)), "time": "2026-03-01T10:00:00Z"},
        {**changed(file("1B", "B.pdf", PDF)), "time": "2026-03-01T10:01:00Z"},
    ]
    changes(source, "t1", entries, new_start="t2")
    download(source, "1A", "a")
    download(source, "1B", "b")
    result = await connect(source, files=Reader()).pull({**cursor(), "documents": True})
    half = next(c for c in result.checkpoints if "changes" in c)
    assert half["feeds"] == {"my-drive": "t1"}
    assert "changes" not in result.cursor

    resumed = await connect(source, files=Reader()).pull(half)
    assert [item.external_id for item in resumed.upserts] == ["1B"]
    # A file that changed again since is read again.
    later = drive()
    changes(later, "t1", [{**entries[0], "time": "2026-03-01T11:00:00Z"}, entries[1]])
    download(later, "1A", "a2")
    download(later, "1B", "b")
    resumed = await connect(later, files=Reader()).pull(half)
    assert [item.body for item in resumed.upserts] == ["a2", "b"]


async def test_a_renamed_folder_is_listed_from_the_saved_position():
    source = drive()
    renamed = folder(POLICIES, "Company policies")
    changes(source, "t1", [changed(renamed)], new_start="t2")
    children(source, POLICIES, [file("1Leave", "Leave", parent=POLICIES)])
    export(source, "1Leave", "# Leave")
    position = cursor(**{POLICIES: _digest(POLICIES_FOLDER)})
    result = await connect(source).pull(position)
    waiting = next(c for c in result.checkpoints if "walk" in c)
    assert waiting["feeds"] == {"my-drive": "t2"}

    changes(source, "t2", [])
    resumed = await connect(source).pull(waiting)
    assert [i.metadata["path"] for i in resumed.upserts] == ["Handbook / Company policies"]


async def test_a_folder_renamed_then_removed_is_not_listed():
    source = drive()
    renamed = folder(POLICIES, "Company policies")
    changes(source, "t1", [changed(renamed), removed(POLICIES)])
    result = await connect(source).pull(cursor(**{POLICIES: _digest(POLICIES_FOLDER)}))
    assert result.deletes == [POLICIES]
    assert paths(source, "/files") == []
