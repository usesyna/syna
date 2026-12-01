"""First sync: walking folders, reading each file type, and saving the position."""

from datetime import UTC, datetime

import pytest
from drive_fakes import (
    DOC,
    DRIVE,
    MY_DRIVE_ROOT,
    PDF,
    ROOT,
    SHEET,
    SLIDES,
    changes,
    children,
    connect,
    drive,
    export,
    file,
    folder,
    paths,
)
from syna_connector_google_common.testing import OAUTH_CONFIG, OAUTH_SECRETS, add_token
from syna_connector_google_drive import GoogleDriveConnector
from syna_connector_sdk import ItemDelete, PermissionLostError, RateLimitedError, TransientError
from syna_connector_sdk.testing import ConnectorTester, MockSource

POLICIES = "1PoliciesFolder"


def handbook() -> MockSource:
    source = drive()
    children(
        source,
        ROOT,
        [
            folder(POLICIES, "Policies"),
            file("1DocWelcome", "Welcome"),
            file("1SheetBudget", "Budget", SHEET),
            file("1SlidesKickoff", "Kickoff", SLIDES),
            file("1TxtNotes", "notes.txt", "text/plain", size="11"),
            file("1MdReadme", "README.md", "text/markdown", size="9"),
            file("1PdfContract", "Contract.pdf", PDF),
            file("1PngLogo", "logo.png", "image/png"),
        ],
    )
    children(source, POLICIES, [file("1DocLeave", "Leave", parent=POLICIES, owners=[])])
    export(source, "1DocWelcome", "# Welcome\n\nHello **team**.")
    export(source, "1SheetBudget", "Item,Cost\r\nLaptop,1200\r\n", "text/csv")
    export(source, "1SlidesKickoff", "Kickoff\n\nGoals for Q3", "text/plain")
    export(source, "1DocLeave", "# Leave")
    source.add("GET", f"{DRIVE}/files/1TxtNotes", params={"alt": "media"}, text="plain notes")
    source.add("GET", f"{DRIVE}/files/1MdReadme", params={"alt": "media"}, text="# Readme\n")
    changes(source, "start-1", [])
    return source


async def test_first_sync_imports_every_supported_file():
    source = handbook()
    run = connect(source)
    result = await run.pull()

    items = {item.external_id: item for item in result.upserts}
    assert list(items) == [
        "1DocWelcome",
        "1SheetBudget",
        "1SlidesKickoff",
        "1TxtNotes",
        "1MdReadme",
        "1PdfContract",
        "1DocLeave",
    ]
    welcome = items["1DocWelcome"]
    assert welcome.type == "document"
    assert welcome.title == "Welcome"
    assert welcome.body == "# Welcome\n\nHello **team**."
    assert welcome.body_format == "markdown"
    assert welcome.url == "https://docs.google.com/document/d/1DocWelcome/edit"
    assert (welcome.author.name, welcome.author.external_id) == ("Ada Lovelace", "ada@acme.example")
    assert welcome.created_at == datetime(2026, 1, 10, 9, tzinfo=UTC)
    assert welcome.updated_at == datetime(2026, 2, 1, 10, tzinfo=UTC)
    assert welcome.restricted is False
    assert welcome.metadata == {
        "mime_type": DOC,
        "path": "Handbook",
        "content": "full",
        "owner": "Ada Lovelace",
        "last_modified_by": "Grace Hopper",
    }

    assert items["1SheetBudget"].body == "Item,Cost\nLaptop,1200"
    assert items["1SheetBudget"].body_format == "text"
    assert items["1SlidesKickoff"].body == "Kickoff\n\nGoals for Q3"
    assert items["1TxtNotes"].body == "plain notes"
    assert items["1MdReadme"].body_format == "markdown"

    contract = items["1PdfContract"]
    assert contract.body == (
        "PDF file in Google Drive. Syna imports its name and location only. "
        "Open it in Google Drive to read it."
    )
    assert contract.metadata["content"] == "not_imported"

    leave = items["1DocLeave"]
    assert leave.metadata["path"] == "Handbook / Policies"
    # Shared drive files have no owner: the last editor is the author.
    assert leave.author.name == "Grace Hopper"
    assert "owner" not in leave.metadata

    assert result.deletes == []
    assert result.cursor == {
        "roots": [ROOT],
        "feeds": {"my-drive": "start-1"},
        "folders": {
            ROOT: result.cursor["folders"][ROOT],
            POLICIES: result.cursor["folders"][POLICIES],
        },
        "parents": {POLICIES: ROOT},
    }
    assert {item.parent_external_id for item in result.upserts} == {ROOT, POLICIES}
    assert (leave.parent_external_id, leave.parent_is_scope) == (POLICIES, True)
    run.assert_no_secret_leaked(result)


async def test_listings_and_downloads_are_scoped_and_capped():
    source = handbook()
    await connect(source).pull()
    first = paths(source, "/files")[0]
    assert first == {
        "q": f"'{ROOT}' in parents and trashed = false",
        "orderBy": "folder,name",
        "pageSize": "1000",
        "fields": first["fields"],
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    assert "inheritedPermissionsDisabled" in first["fields"]
    download = next(r for r in source.requests if r.url.path.endswith("/1TxtNotes"))
    assert download.headers["Range"] == "bytes=0-799999"


async def test_the_start_token_is_taken_before_the_walk():
    source = handbook()
    await connect(source).pull()
    called = [r.url.path for r in source.requests]
    assert called.index("/drive/v3/changes/startPageToken") < called.index("/drive/v3/files")


async def test_every_listing_page_is_a_checkpoint_and_a_walk_resumes():
    source = drive()
    children(source, ROOT, [folder(POLICIES, "Policies"), file("1A", "A")], following="p2")
    children(source, ROOT, [file("1B", "B")], page="p2")
    children(source, POLICIES, [file("1C", "C", parent=POLICIES)])
    for file_id in ("1A", "1B", "1C"):
        export(source, file_id, file_id)
    changes(source, "start-1", [])

    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == ["1A", "1B", "1C"]
    walks = [checkpoint.get("walk") for checkpoint in result.checkpoints]
    assert walks[0]["page"] == "p2"
    assert [entry["id"] for entry in walks[0]["queue"]] == [ROOT, POLICIES]
    assert walks[1]["page"] is None
    assert [entry["id"] for entry in walks[1]["queue"]] == [POLICIES]
    assert walks[2:] == [{"queue": [], "page": None}, None, None]

    # Interrupted after the first page: the walk continues where it stopped.
    resumed = await connect(source).pull(result.checkpoints[0])
    assert [item.external_id for item in resumed.upserts] == ["1B", "1C"]


async def test_a_shared_drive_is_walked_within_the_drive():
    shared = "0AEngineering1"
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        f"{DRIVE}/files/{shared}",
        json={
            "id": shared,
            "name": "Drive",
            "mimeType": "application/vnd.google-apps.folder",
            "driveId": shared,
        },
    )
    source.add("GET", f"{DRIVE}/drives/{shared}", json={"id": shared, "name": "Engineering"})
    source.add(
        "GET",
        f"{DRIVE}/changes/startPageToken",
        params={"driveId": shared},
        json={"startPageToken": "eng-1"},
    )
    children(source, shared, [file("1Spec", "Spec", parent=shared, driveId=shared, owners=None)])
    export(source, "1Spec", "# Spec")
    source.add(
        "GET",
        f"{DRIVE}/changes",
        params={"driveId": shared},
        json={"changes": [], "newStartPageToken": "eng-1"},
    )

    result = await connect(source, folders=[shared]).pull()
    (spec,) = result.upserts
    assert spec.metadata["path"] == "Engineering"
    listing = paths(source, "/files")[0]
    assert (listing["corpora"], listing["driveId"]) == ("drive", shared)
    assert result.cursor["feeds"] == {shared: "eng-1"}
    assert paths(source, "/changes")[0]["driveId"] == shared


async def test_file_types_turned_off_are_removed():
    source = handbook()
    result = await connect(
        source, google_sheets=False, google_slides=False, text_files=False, other_files=False
    ).pull()
    assert [item.external_id for item in result.upserts] == ["1DocWelcome", "1DocLeave"]
    assert result.deletes == [
        "1SheetBudget",
        "1SlidesKickoff",
        "1TxtNotes",
        "1MdReadme",
        "1PdfContract",
    ]
    exported = {r.url.path for r in source.requests if r.url.path.endswith("/export")}
    assert exported == {"/drive/v3/files/1DocWelcome/export", "/drive/v3/files/1DocLeave/export"}


async def test_an_unreadable_folder_does_not_block_the_others():
    source = handbook()
    source.add("GET", f"{DRIVE}/files/1GoneFolder000", status=404, json={"error": {"code": 404}})
    result = await connect(source, folders=["1GoneFolder000", ROOT]).pull(raise_errors=False)
    assert len(result.upserts) == 7
    assert isinstance(result.error, PermissionLostError)
    assert "1GoneFolder000" in result.error.message
    assert result.cursor["roots"] == [ROOT]


async def test_oauth_credentials_work_the_same():
    source = handbook()
    run = ConnectorTester(
        GoogleDriveConnector(),
        source=source,
        config={**OAUTH_CONFIG, "folders": [ROOT]},
        secrets=OAUTH_SECRETS,
    )
    result = await run.pull()
    assert len(result.upserts) == 7
    run.assert_no_secret_leaked(result)


async def test_a_lasting_rate_limit_keeps_the_progress_already_saved():
    source = drive()
    children(source, ROOT, [file("1A", "A")], following="p2")
    source.add(
        "GET",
        f"{DRIVE}/files",
        params={"pageToken": "p2"},
        status=403,
        json={"error": {"code": 403, "errors": [{"reason": "userRateLimitExceeded"}]}},
    )
    export(source, "1A", "A")
    run = connect(source)
    result = await run.pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert [item.external_id for item in result.upserts] == ["1A"]
    assert result.cursor["walk"]["page"] == "p2"
    assert run.sleeps == [1.0, 2.0, 4.0]


async def test_a_server_error_is_retried():
    source = drive()
    children(source, ROOT, [file("1DocWelcome", "Welcome")])
    source.add(
        "GET",
        f"{DRIVE}/files/1DocWelcome/export",
        params={"mimeType": "text/markdown"},
        status=503,
        text="unavailable",
    )
    export(source, "1DocWelcome", "# Welcome")
    changes(source, "start-1", [])
    run = connect(source)
    result = await run.pull()
    assert result.upserts[0].body == "# Welcome"
    assert len(run.sleeps) == 1


async def test_a_lasting_server_error_ends_the_sync():
    source = drive()
    source.add("GET", f"{DRIVE}/files", status=500, text="boom")
    with pytest.raises(TransientError):
        await connect(source).pull()


async def test_a_file_deleted_during_the_sync_is_removed():
    source = drive()
    children(source, ROOT, [file("1Gone", "Gone")])
    source.add("GET", f"{DRIVE}/files/1Gone/export", status=404, json={"error": {"code": 404}})
    changes(source, "start-1", [])
    result = await connect(source).pull()
    assert result.events[0] == ItemDelete("1Gone")


async def test_items_of_a_root_folder_in_my_drive_have_its_name_as_path():
    source = drive(folder(ROOT, "Team Handbook", MY_DRIVE_ROOT))
    children(source, ROOT, [file("1A", "A")])
    export(source, "1A", "A")
    changes(source, "start-1", [])
    result = await connect(source).pull()
    assert result.upserts[0].metadata["path"] == "Team Handbook"
