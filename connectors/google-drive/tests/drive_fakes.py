"""Drive API objects and a mocked Drive, trimmed to the fields the connector reads."""

from typing import Any

from syna_connector_google_common.testing import add_token, service_account_key
from syna_connector_google_drive import GoogleDriveConnector
from syna_connector_sdk import FileText
from syna_connector_sdk.testing import ConnectorTester, MockSource

DRIVE = "https://www.googleapis.com/drive/v3"
FOLDER = "application/vnd.google-apps.folder"
DOC = "application/vnd.google-apps.document"
SHEET = "application/vnd.google-apps.spreadsheet"
SLIDES = "application/vnd.google-apps.presentation"
PDF = "application/pdf"
WORD = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
OLD_WORD = "application/msword"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ROOT = "1HandbookRootFolder"
MY_DRIVE_ROOT = "0AMyDriveRootFolder"
CONFIG = {"auth": "service_account", "folders": [ROOT]}
SECRETS = {"service_account_json": service_account_key()}


def folder(
    folder_id: str,
    name: str,
    parent: str = ROOT,
    *,
    drive: str | None = None,
    limited: bool = False,
    trashed: bool = False,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": folder_id,
        "name": name,
        "mimeType": FOLDER,
        "parents": [parent],
        "trashed": trashed,
        "inheritedPermissionsDisabled": limited,
    }
    if drive:
        data["driveId"] = drive
    return data


def file(
    file_id: str,
    name: str,
    mime_type: str = DOC,
    parent: str = ROOT,
    **extra: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": file_id,
        "name": name,
        "mimeType": mime_type,
        "parents": [parent],
        "trashed": False,
        "createdTime": "2026-01-10T09:00:00.000Z",
        "modifiedTime": "2026-02-01T10:00:00.000Z",
        "webViewLink": f"https://docs.google.com/document/d/{file_id}/edit",
        "owners": [{"displayName": "Ada Lovelace", "emailAddress": "ada@acme.example"}],
        "lastModifyingUser": {"displayName": "Grace Hopper", "emailAddress": "grace@acme.example"},
    }
    data.update(extra)
    return data


def listing(files: list[dict[str, Any]], token: str | None = None) -> dict[str, Any]:
    page: dict[str, Any] = {"files": files}
    if token:
        page["nextPageToken"] = token
    return page


def drive(root: dict[str, Any] | None = None, *, start: str = "start-1") -> MockSource:
    """A Drive holding the Handbook folder; the test registers its content."""
    source = MockSource()
    add_token(source)
    root = root or folder(ROOT, "Handbook", MY_DRIVE_ROOT)
    source.add("GET", f"{DRIVE}/files/{root['id']}", json=root)
    source.add("GET", f"{DRIVE}/changes/startPageToken", json={"startPageToken": start})
    return source


def children(
    source: MockSource,
    folder_id: str,
    files: list[dict[str, Any]],
    *,
    page: str | None = None,
    following: str | None = None,
    trashed: bool = False,
) -> None:
    query = f"'{folder_id}' in parents" + ("" if trashed else " and trashed = false")
    params = {"q": query}
    if page:
        params["pageToken"] = page
    source.add("GET", f"{DRIVE}/files", params=params, json=listing(files, following))


def export(source: MockSource, file_id: str, text: str, mime_type: str = "text/markdown") -> None:
    source.add("GET", f"{DRIVE}/files/{file_id}/export", params={"mimeType": mime_type}, text=text)


def changes(
    source: MockSource,
    token: str,
    entries: list[dict[str, Any]],
    *,
    following: str | None = None,
    new_start: str | None = None,
) -> None:
    page: dict[str, Any] = {"changes": entries}
    if following:
        page["nextPageToken"] = following
    else:
        page["newStartPageToken"] = new_start or token
    source.add("GET", f"{DRIVE}/changes", params={"pageToken": token}, json=page)


def changed(data: dict[str, Any]) -> dict[str, Any]:
    return {"changeType": "file", "fileId": data["id"], "removed": False, "file": data}


def removed(file_id: str) -> dict[str, Any]:
    return {"changeType": "file", "fileId": file_id, "removed": True}


def cursor(parents: dict[str, str] | None = None, **folders: str) -> dict[str, Any]:
    """The cursor after a first sync of the Handbook folder.

    Folders below it sit right in it unless ``parents`` says otherwise.
    """
    return {
        "roots": [ROOT],
        "feeds": {"my-drive": "t1"},
        "folders": {ROOT: "x", **folders},
        "parents": {**dict.fromkeys(folders, ROOT), **(parents or {})},
    }


class Reader:
    """Stands in for the reader of the core: a document is its own text."""

    max_bytes = 1000

    def __init__(self, **outcomes: FileText) -> None:
        #: What reading a file answers, by its name without the extension.
        self.outcomes = outcomes
        self.read_files: list[str] = []

    async def read(self, data: bytes, file_name: str) -> FileText:
        self.read_files.append(file_name)
        return self.outcomes.get(file_name.split(".")[0]) or FileText("done", data.decode())


def connect(source: MockSource, *, files: Reader | None = None, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        GoogleDriveConnector(),
        source=source,
        config={**CONFIG, **config},
        secrets=SECRETS,
        files=files,
    )


def download(source: MockSource, file_id: str, text: str = "", **answer: Any) -> None:
    """What downloading an uploaded file gives."""
    answer = answer or {"text": text}
    source.add("GET", f"{DRIVE}/files/{file_id}", params={"alt": "media"}, **answer)


def paths(source: MockSource, path: str) -> list[dict[str, str]]:
    """Query parameters of the requests sent to a path of the API, in order."""
    return [dict(r.url.params) for r in source.requests if r.url.path == f"/drive/v3{path}"]
