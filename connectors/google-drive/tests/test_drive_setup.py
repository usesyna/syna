"""Guided setup: check, discover and estimate, with what an admin is told when it fails."""

import pytest
from drive_fakes import (
    DOC,
    DRIVE,
    FOLDER,
    MY_DRIVE_ROOT,
    PDF,
    ROOT,
    children,
    connect,
    drive,
    file,
    folder,
    listing,
    paths,
)
from pydantic import ValidationError
from syna_connector_google_common.testing import (
    ACCESS_TOKEN,
    OAUTH_CONFIG,
    OAUTH_SECRETS,
    SERVICE_ACCOUNT_EMAIL,
    TOKEN_URL,
    add_token,
)
from syna_connector_google_drive import DriveConfig, GoogleDriveConnector
from syna_connector_sdk import PermissionLostError
from syna_connector_sdk.testing import ConnectorTester, MockSource

ABOUT = {"user": {"displayName": "Syna reader", "emailAddress": SERVICE_ACCOUNT_EMAIL}}


def google_error(status: int, reason: str, detail: str | None = None) -> dict:
    error = {"code": status, "message": "Refused.", "errors": [{"reason": reason}]}
    if detail:
        error["details"] = [{"reason": detail}]
    return {"error": error}


def test_manifest_describes_the_setup_form():
    described = GoogleDriveConnector.manifest.describe()
    assert described["key"] == "google_drive"
    assert described["discovery_field"] == "folders"
    assert described["capabilities"] == ["discovery", "pull"]
    config = described["config_schema"]
    assert config["required"] == ["auth"]
    assert config["properties"]["restricted_content"]["default"] == "skip"
    assert set(described["secrets_schema"]["properties"]) == {
        "service_account_json",
        "client_secret",
        "refresh_token",
    }
    assert GoogleDriveConnector.actions() == ()


def test_folders_accept_addresses_and_ids():
    config = DriveConfig(
        auth="oauth",
        folders=[
            "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOp?usp=sharing",
            "https://drive.google.com/drive/u/1/folders/0ASharedDriveId12",
            "https://drive.google.com/open?id=1ZyXwVuTsRqPoNmLk",
            " 1PlainFolderId0123 ",
        ],
    )
    assert config.folders == [
        "1AbCdEfGhIjKlMnOp",
        "0ASharedDriveId12",
        "1ZyXwVuTsRqPoNmLk",
        "1PlainFolderId0123",
    ]
    for value in ("Handbook", "https://example.com/x", "short"):
        with pytest.raises(ValidationError):
            DriveConfig(auth="oauth", folders=[value])


async def test_check_with_a_service_account():
    source = drive()
    source.add("GET", f"{DRIVE}/about", json=ABOUT)
    run = connect(source)
    result = await run.check()
    assert result.ok
    assert (
        result.message
        == f"Connected to Google Drive as {SERVICE_ACCOUNT_EMAIL}. 1 folder can be read."
    )
    token, *calls = source.requests
    assert str(token.url) == TOKEN_URL
    assert all(r.headers["Authorization"] == f"Bearer {ACCESS_TOKEN}" for r in calls)
    run.assert_no_secret_leaked(result)


async def test_check_with_oauth_before_choosing_folders():
    source = MockSource()
    add_token(source)
    source.add("GET", f"{DRIVE}/about", json={"user": {"emailAddress": "ada@acme.example"}})
    run = ConnectorTester(
        GoogleDriveConnector(), source=source, config=OAUTH_CONFIG, secrets=OAUTH_SECRETS
    )
    result = await run.check()
    assert result.ok
    assert result.message == (
        "Connected to Google Drive as ada@acme.example. "
        "Choose the folders or shared drives to import."
    )
    run.assert_no_secret_leaked(result)


async def test_check_says_to_share_the_folder_with_the_service_account():
    source = MockSource()
    add_token(source)
    source.add("GET", f"{DRIVE}/about", json=ABOUT)
    source.add("GET", f"{DRIVE}/files/{ROOT}", status=404, json=google_error(404, "notFound"))
    result = await connect(source).check()
    assert not result.ok
    assert result.message == (
        f"The folder {ROOT} does not exist or cannot be opened "
        "with the credentials of this connection."
    )
    assert f"share the folder with {SERVICE_ACCOUNT_EMAIL} (Viewer is enough)" in result.fix


async def test_check_with_oauth_and_a_folder_out_of_reach():
    source = MockSource()
    add_token(source)
    source.add("GET", f"{DRIVE}/about", json=ABOUT)
    source.add("GET", f"{DRIVE}/files/{ROOT}", status=404, json=google_error(404, "notFound"))
    run = ConnectorTester(
        GoogleDriveConnector(),
        source=source,
        config={**OAUTH_CONFIG, "folders": [ROOT]},
        secrets=OAUTH_SECRETS,
    )
    result = await run.check()
    assert not result.ok
    assert "Google account of the connection can open it" in result.fix


async def test_check_when_the_drive_api_is_not_enabled():
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        f"{DRIVE}/about",
        status=403,
        json=google_error(403, "accessNotConfigured", "SERVICE_DISABLED"),
    )
    result = await connect(source).check()
    assert not result.ok
    assert result.message == (
        "The Google Drive API is not enabled in the Google Cloud project of these credentials."
    )
    assert "choose Enable" in result.fix


async def test_check_when_the_authorization_was_revoked():
    source = MockSource()
    source.add("POST", TOKEN_URL, status=400, json={"error": "invalid_grant"})
    run = ConnectorTester(
        GoogleDriveConnector(),
        source=source,
        config={**OAUTH_CONFIG, "folders": [ROOT]},
        secrets=OAUTH_SECRETS,
    )
    result = await run.check()
    assert not result.ok
    assert (
        result.message == "The Google authorization of this connection was revoked or has expired."
    )


async def test_check_refuses_a_file_given_as_folder():
    source = MockSource()
    add_token(source)
    source.add("GET", f"{DRIVE}/about", json=ABOUT)
    source.add("GET", f"{DRIVE}/files/{ROOT}", json=file(ROOT, "Budget"))
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "'Budget' is a file, not a folder."


async def test_check_reports_a_trashed_folder():
    source = drive(folder(ROOT, "Handbook", MY_DRIVE_ROOT, trashed=True))
    source.add("GET", f"{DRIVE}/about", json=ABOUT)
    result = await connect(source).check()
    assert not result.ok
    assert result.message == "The folder 'Handbook' is in the trash."


async def test_discover_lists_shared_drives_then_folders():
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        f"{DRIVE}/drives",
        json={"drives": [{"id": "0AEngineering1", "name": "Engineering"}], "nextPageToken": "d2"},
    )
    source.add(
        "GET",
        f"{DRIVE}/drives",
        params={"pageToken": "d2"},
        json={"drives": [{"id": "0ASales000001", "name": "Sales"}]},
    )
    source.add(
        "GET",
        f"{DRIVE}/files",
        json=listing(
            [
                {"id": "1HandbookRootFolder", "name": "Handbook"},
                {"id": "1SharedFolder00", "name": "Board", "sharingUser": {"displayName": "Ada"}},
                {"id": "0ASales000001", "name": "Sales"},
            ]
        ),
    )
    run = connect(source, folders=[])
    resources = await run.discover()
    assert [(r.id, r.name, r.description) for r in resources] == [
        ("0AEngineering1", "Engineering", "Shared drive"),
        ("0ASales000001", "Sales", "Shared drive"),
        ("1HandbookRootFolder", "Handbook", "Folder"),
        ("1SharedFolder00", "Board", "Folder shared by Ada"),
    ]
    assert resources[0].url == "https://drive.google.com/drive/folders/0AEngineering1"
    (query,) = paths(source, "/files")
    assert query["q"] == (
        f"mimeType = '{FOLDER}' and trashed = false and ('root' in parents or sharedWithMe = true)"
    )
    run.assert_no_secret_leaked(resources)


async def test_estimate_counts_the_files_to_import_in_every_folder():
    source = drive()
    children(
        source,
        ROOT,
        [folder("1PoliciesFolder", "Policies"), file("1A", "A"), file("1Img", "Logo", "image/png")],
    )
    children(source, "1PoliciesFolder", [file("1B", "B", PDF), file("1C", "C", DOC)])
    estimate = await connect(source).estimate()
    assert (estimate.items, estimate.note) == (3, None)
    without_pdf = await connect(source, other_files=False).estimate()
    assert without_pdf.items == 2


async def test_estimate_stops_early_on_huge_folders():
    source = drive()
    source.add("GET", f"{DRIVE}/files", json=listing([file("1A", "A")], token="more"))
    estimate = await connect(source).estimate()
    assert estimate.items == 50
    assert estimate.note.startswith("At least this many")


async def test_estimate_reports_an_unreadable_folder():
    source = MockSource()
    add_token(source)
    source.add("GET", f"{DRIVE}/files/{ROOT}", status=404, json=google_error(404, "notFound"))
    with pytest.raises(PermissionLostError, match=ROOT):
        await connect(source).estimate()
