"""The Google Drive connector.

A first sync walks the chosen folders and shared drives. Later syncs read the Drive change
log (one per shared drive involved, plus one for My Drive) from the page token saved in the
cursor, and re-walk a folder only when it was renamed, moved or had its access changed.

Every file names its folder as its parent, and the cursor keeps the parent of every folder
below the chosen ones (folders only, never files). A folder trashed, moved out, deleted or no
longer visible is then removed with all the folders below it, and the engine removes the
files they hold, without listing them: the source may no longer allow it. A chosen folder that
can no longer be read, or that is no longer chosen, is removed the same way before the position
moves on; it is imported again from scratch if it comes back.

PDF and Word files are read by the core (``ctx.files``), which can take a minute each: the
position is also saved in the middle of a page, with what was done of it. Connections that
imported these files before they were read list their folders once more, for them alone.
"""

import hashlib
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from syna_connector_google_common import GoogleClient, error_reasons, service_account
from syna_connector_sdk import (
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    ConnectorError,
    Context,
    Estimate,
    Event,
    FileReader,
    InvalidConfigurationError,
    ItemDelete,
    ItemUpsert,
    Manifest,
    PermissionLostError,
    Resource,
)

from .config import DriveConfig, DriveSecrets
from .mapping import (
    DOCUMENTS,
    EXPORTS,
    FILE_FIELDS,
    FOLDER,
    MAX_BYTES,
    OLD_WORD,
    TEXT_FILES,
    Content,
    Location,
    document_content,
    file_item,
    placeholder,
    setting_for,
    text_content,
)
from .version import __version__

DRIVE = "https://www.googleapis.com/drive/v3"
SCOPE = "https://www.googleapis.com/auth/drive.readonly"
#: Key of the change log of My Drive (and of what is shared with the account) in the cursor.
MY_DRIVE = "my-drive"
PAGE_SIZE = 1000
#: Seconds after which the position is saved again within a page.
SAVE_EVERY = 60.0
#: Folders deeper than this below a chosen folder are treated as out of scope.
MAX_DEPTH = 100
#: Listing requests an estimate may spend before answering "at least".
ESTIMATE_REQUESTS = 50
ALL_DRIVES = {"supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
FOLDER_FIELDS = "id,name,mimeType,parents,driveId,trashed,inheritedPermissionsDisabled"
CHANGE_FIELDS = (
    f"nextPageToken,newStartPageToken,changes(changeType,fileId,removed,time,file({FILE_FIELDS}))"
)
#: 403 reasons Drive gives when the owner forbids downloading or copying a file.
NOT_ALLOWED = frozenset({"cannotExportFile", "cannotDownloadFile", "cannotCopyFile"})
#: 403 reasons that concern one file, with the state its item gets.
FILE_REFUSALS = {
    "exportSizeLimitExceeded": "too_large",
    "cannotDownloadAbusiveFile": "flagged",
    "downloadQuotaExceeded": "busy",
    **dict.fromkeys(NOT_ALLOWED, "not_allowed"),
}

type DriveContext = Context[DriveConfig, DriveSecrets]
#: A folder to list: its id, shared drive, path of names and whether access is limited.
type Entry = dict[str, Any]


@dataclass(frozen=True)
class _Root:
    """A folder or shared drive chosen in the configuration."""

    id: str
    name: str
    drive_id: str | None
    folder: dict[str, Any]

    @property
    def feed(self) -> str:
        """The change log that reports the changes inside it."""
        return self.drive_id or MY_DRIVE

    def entry(self) -> Entry:
        return {"id": self.id, "drive": self.drive_id, "path": [self.name], "restricted": False}


class GoogleDriveConnector(Connector[DriveConfig, DriveSecrets]):
    manifest = Manifest(
        key="google_drive",
        name="Google Drive",
        description=(
            "Imports Google Docs, Sheets, Slides and text files from Google Drive folders "
            "and shared drives."
        ),
        version=__version__,
        config_model=DriveConfig,
        secrets_model=DriveSecrets,
        capabilities={Capability.PULL, Capability.DISCOVERY},
        discovery_field="folders",
    )

    def __init__(self) -> None:
        self._drive = GoogleClient("Google Drive API", (SCOPE,))

    async def check(self, ctx: DriveContext) -> CheckResult:
        about = await self._get(ctx, "/about", {"fields": "user(displayName,emailAddress)"})
        user = about.json().get("user") or {}
        who = f"Connected to Google Drive as {user.get('emailAddress') or 'the account'}."
        if not ctx.config.folders:
            return CheckResult.success(f"{who} Choose the folders or shared drives to import.")
        roots, problems = await self._roots(ctx)
        if problems:
            return CheckResult.from_error(next(iter(problems.values())))
        count = "1 folder" if len(roots) == 1 else f"{len(roots)} folders"
        return CheckResult.success(f"{who} {count} can be read.")

    async def discover(self, ctx: DriveContext) -> list[Resource]:
        resources: list[Resource] = []
        async for page in self._pages(
            ctx, "/drives", {"pageSize": 100, "fields": "nextPageToken,drives(id,name)"}
        ):
            resources.extend(
                Resource(
                    id=drive["id"],
                    name=drive["name"],
                    description="Shared drive",
                    url=_folder_url(drive["id"]),
                )
                for drive in page.get("drives") or []
            )
        listing = {
            "q": (
                f"mimeType = '{FOLDER}' and trashed = false "
                "and ('root' in parents or sharedWithMe = true)"
            ),
            "orderBy": "name",
            "pageSize": PAGE_SIZE,
            "fields": "nextPageToken,files(id,name,sharingUser(displayName))",
            **ALL_DRIVES,
        }
        seen = {resource.id for resource in resources}
        async for page in self._pages(ctx, "/files", listing):
            for folder in page.get("files") or []:
                if folder["id"] in seen:
                    continue
                seen.add(folder["id"])
                sharer = (folder.get("sharingUser") or {}).get("displayName")
                resources.append(
                    Resource(
                        id=folder["id"],
                        name=folder["name"],
                        description=f"Folder shared by {sharer}" if sharer else "Folder",
                        url=_folder_url(folder["id"]),
                    )
                )
        return resources

    async def estimate(self, ctx: DriveContext) -> Estimate:
        roots, problems = await self._roots(ctx)
        if problems:
            raise next(iter(problems.values()))
        fields = "nextPageToken,files(id,mimeType,name,driveId,inheritedPermissionsDisabled)"
        queue = [root.entry() for root in roots.values()]
        count, spent, token = 0, 0, None
        while queue and spent < ESTIMATE_REQUESTS:
            entry = queue[0]
            page = await self._children(ctx, entry, token, fields=fields)
            spent += 1
            for child in page.get("files") or []:
                if child["mimeType"] == FOLDER:
                    queue.append(_child(entry, child))
                elif self._wanted(ctx, child):
                    count += 1
            token = page.get("nextPageToken")
            if not token:
                queue.pop(0)
        if queue:
            return Estimate(
                items=count,
                note="At least this many: counting stopped early because the folders are large.",
            )
        return Estimate(items=count)

    async def pull(self, ctx: DriveContext) -> AsyncIterator[Event]:
        roots, problems = await self._roots(ctx)
        stored = ctx.cursor
        state: dict[str, Any] = {
            # Roots already walked; one that became unreadable is walked again when it returns.
            # A cursor saved before folders had parents walks them again, to record them.
            "roots": [
                root for root in stored.get("roots", []) if root in roots and "parents" in stored
            ],
            "feeds": dict(stored.get("feeds", {})),
            "folders": dict(stored.get("folders", {})),
            # The folder each folder below a chosen one sits in.
            "parents": dict(stored.get("parents", {})),
        }
        if "walk" in stored:
            state["walk"] = stored["walk"]
        if stored.get("changes", {}).get("feed") in state["feeds"]:
            state["changes"] = stored["changes"]
        # Chosen folders walked before that can no longer be read, or are no longer chosen:
        # what was imported from them goes before anything else is saved.
        lost = [root for root in stored.get("roots", []) if root not in roots]
        for root in lost:
            for event in _removals(state, root):
                yield event
        if ctx.files is not None and ctx.config.other_files:
            # Whether PDF and Word files are read; imported by name before, they are read now.
            state["documents"] = True
            if "documents" not in stored:
                for root_id in state["roots"]:
                    _enqueue(state, {**roots[root_id].entry(), "documents": True})
        for root in roots.values():
            if root.id in state["roots"]:
                continue
            # The change log position is taken before the walk, so nothing falls in between.
            if root.feed not in state["feeds"]:
                state["feeds"][root.feed] = await self._start_token(ctx, root.feed)
            _enqueue(state, root.entry())
            state["folders"][root.id] = _digest(root.folder)
            state["roots"].append(root.id)

        if "walk" in state:
            async for event in self._walk(ctx, state):
                yield event
        needed = {root.feed for root in roots.values()}
        state["feeds"] = {feed: token for feed, token in state["feeds"].items() if feed in needed}
        if state.get("changes", {}).get("feed") not in needed:
            state.pop("changes", None)
        yield Checkpoint(state)

        found: dict[str, dict[str, Any] | None] = {}
        for feed in sorted(state["feeds"]):
            async for event in self._changes(ctx, feed, roots, state, found):
                yield event
        if problems:
            folder_id, problem = next(iter(problems.items()))
            if folder_id in lost:
                raise _removed(problem)
            raise problem

    async def _walk(self, ctx: DriveContext, state: dict[str, Any]) -> AsyncIterator[Event]:
        """List the folders queued in the cursor, saving the position after every page, and
        within a page that takes long."""
        walk = state["walk"]
        saved = time.monotonic()
        while walk["queue"]:
            entry = walk["queue"][0]
            page = await self._children(ctx, entry, walk["page"])
            done = list(walk.get("done", []))
            before = set(done)
            for child in page.get("files") or []:
                if child["id"] in before:
                    continue
                async for event in self._child_events(ctx, entry, child, state):
                    yield event
                done.append(child["id"])
                if time.monotonic() - saved >= SAVE_EVERY:
                    walk["done"] = done
                    yield Checkpoint(state)
                    saved = time.monotonic()
            walk.pop("done", None)
            walk["page"] = page.get("nextPageToken")
            if not walk["page"]:
                walk["queue"].pop(0)
            yield Checkpoint(state)
            saved = time.monotonic()
        del state["walk"]

    async def _child_events(
        self, ctx: DriveContext, parent: Entry, child: dict[str, Any], state: dict[str, Any]
    ) -> AsyncIterator[Event]:
        """A file of a listed folder, or a folder to list in its turn."""
        if child["mimeType"] != FOLDER:
            async for event in self._file_events(ctx, child, _location(parent)):
                yield event
        elif not parent.get("documents"):
            state["folders"][child["id"]] = _digest(child)
            state["parents"][child["id"]] = parent["id"]
            _enqueue(state, _child(parent, child))
        elif child["id"] in state["folders"]:
            # Listed for its documents alone: what changed in the folder itself, and folders
            # not known yet, are left to the change log.
            _enqueue(state, _child(parent, child))

    async def _file_events(
        self, ctx: DriveContext, file: dict[str, Any], location: Location
    ) -> AsyncIterator[Event]:
        setting = setting_for(file["mimeType"])
        if setting is None:
            return
        if not getattr(ctx.config, setting):
            # The type was turned off: a copy imported earlier goes away.
            yield ItemDelete(file["id"])
            return
        if location.restricted and not ctx.config.import_restricted:
            yield ItemDelete(file["id"])
            return
        content = await self._content(ctx, file)
        if content is None:
            yield ItemDelete(file["id"])
            return
        yield ItemUpsert(file_item(file, location, content))

    async def _content(self, ctx: DriveContext, file: dict[str, Any]) -> Content | None:
        """The text of a file, a placeholder saying why there is none, or None when gone."""
        mime_type = file["mimeType"]
        if mime_type in EXPORTS:
            target, body_format = EXPORTS[mime_type]
            response = await self._get(
                ctx, f"/files/{file['id']}/export", {"mimeType": target}, allow=(403, 404)
            )
        elif mime_type in TEXT_FILES:
            body_format = TEXT_FILES[mime_type]
            response = await self._get(
                ctx,
                f"/files/{file['id']}",
                {"alt": "media", "supportsAllDrives": "true"},
                headers={"Range": f"bytes=0-{MAX_BYTES - 1}"},
                allow=(403, 404, 416),
            )
            if response.status_code == 416:
                # An empty file has no byte to return.
                return text_content("", body_format)
        elif mime_type in DOCUMENTS and ctx.files is not None:
            return await self._document(ctx, file, ctx.files)
        elif mime_type == OLD_WORD and ctx.files is not None:
            return placeholder(
                mime_type, "unsupported", "Syna reads Word files saved as .docx, not as .doc"
            )
        else:
            return placeholder(mime_type, "not_imported")
        if response.status_code == 404:
            return None
        if response.status_code == 403:
            return self._refused(ctx, mime_type, response)
        return text_content(response.content[:MAX_BYTES].decode("utf-8", "replace"), body_format)

    async def _document(
        self, ctx: DriveContext, file: dict[str, Any], reader: FileReader
    ) -> Content | None:
        """The text of a PDF or Word file, as the core reads it."""
        mime_type = file["mimeType"]
        if int(file.get("size") or 0) > reader.max_bytes:
            limit = reader.max_bytes // 2**20
            return placeholder(
                mime_type, "too_large", f"It is larger than {limit} MB, the most Syna reads"
            )
        response = await self._get(
            ctx,
            f"/files/{file['id']}",
            {"alt": "media", "supportsAllDrives": "true"},
            # One byte more than the limit: the reader then sees that the file is over it.
            headers={"Range": f"bytes=0-{reader.max_bytes}"},
            allow=(403, 404, 416),
        )
        if response.status_code == 404:
            return None
        if response.status_code == 403:
            return self._refused(ctx, mime_type, response)
        if response.status_code == 416 or not response.content:
            return placeholder(mime_type, "no_text", "The file is empty")
        name = file.get("name") or f"document{DOCUMENTS[mime_type]}"
        return document_content(mime_type, await reader.read(response.content, name))

    def _refused(self, ctx: DriveContext, mime_type: str, response: httpx.Response) -> Content:
        """The body of a file Google does not hand over; other refusals are raised."""
        reasons = error_reasons(response)
        for reason, state in FILE_REFUSALS.items():
            if reason in reasons:
                return placeholder(mime_type, state)
        raise self._drive.refusal(ctx, reasons)

    async def _changes(
        self,
        ctx: DriveContext,
        feed: str,
        roots: dict[str, _Root],
        state: dict[str, Any],
        found: dict[str, dict[str, Any] | None],
    ) -> AsyncIterator[Event]:
        params: dict[str, Any] = {
            "pageSize": PAGE_SIZE,
            "includeRemoved": "true",
            "fields": CHANGE_FIELDS,
            **ALL_DRIVES,
        }
        if feed != MY_DRIVE:
            params["driveId"] = feed
        while True:
            response = await self._get(
                ctx, "/changes", {**params, "pageToken": state["feeds"][feed]}
            )
            page = response.json()
            # What an interrupted sync did of this page, if it was this one.
            partial = state.get("changes")
            done = []
            if partial and partial["feed"] == feed:
                done = list(state.pop("changes")["done"])
            before = set(done)
            saved = time.monotonic()
            for change in page.get("changes") or []:
                key = f"{change.get('fileId')} {change.get('time')}"
                if key in before:
                    continue
                async for event in self._change_events(ctx, change, roots, state, found):
                    yield event
                done.append(key)
                if time.monotonic() - saved >= SAVE_EVERY:
                    yield Checkpoint({**state, "changes": {"feed": feed, "done": done}})
                    saved = time.monotonic()
            following = page.get("nextPageToken") or page.get("newStartPageToken")
            if following:
                state["feeds"][feed] = following
            yield Checkpoint(state)
            if "walk" in state:
                # Folders this page renamed, moved or brought in.
                async for event in self._walk(ctx, state):
                    yield event
                yield Checkpoint(state)
            if not page.get("nextPageToken"):
                return

    async def _change_events(
        self,
        ctx: DriveContext,
        change: dict[str, Any],
        roots: dict[str, _Root],
        state: dict[str, Any],
        found: dict[str, dict[str, Any] | None],
    ) -> AsyncIterator[Event]:
        if change.get("changeType") == "drive":
            return
        file = change.get("file")
        if change.get("removed") or file is None:
            # Deleted for good, or no longer visible to the account: a folder goes with
            # everything below it.
            for event in _removals(state, change["fileId"]):
                yield event
            return
        if file["mimeType"] == FOLDER:
            found[file["id"]] = file
            async for event in self._folder_change(ctx, file, roots, state, found):
                yield event
            return
        if file.get("trashed"):
            if setting_for(file["mimeType"]):
                yield ItemDelete(file["id"])
            return
        location = await self._locate(ctx, file, roots, found)
        if location is None:
            # Outside the chosen folders, perhaps moved out of them.
            if setting_for(file["mimeType"]):
                yield ItemDelete(file["id"])
            return
        async for event in self._file_events(ctx, file, location):
            yield event

    async def _folder_change(
        self,
        ctx: DriveContext,
        folder: dict[str, Any],
        roots: dict[str, _Root],
        state: dict[str, Any],
        found: dict[str, dict[str, Any] | None],
    ) -> AsyncIterator[Event]:
        known = state["folders"].get(folder["id"])
        location = None
        if not folder.get("trashed"):
            if folder["id"] in roots:
                location = Location(path=(), restricted=False)
            else:
                location = await self._locate(ctx, folder, roots, found)
        if location is None:
            # Trashed or moved out of scope: what it holds goes too, if it was imported.
            if known is not None:
                for event in _removals(state, folder["id"]):
                    yield event
            return
        digest = _digest(folder)
        if known == digest:
            # Only its content changed: those files are reported by their own changes.
            return
        state["folders"][folder["id"]] = digest
        if folder["id"] not in roots:
            state["parents"][folder["id"]] = folder["parents"][0]
        if folder["id"] in roots:
            entry = roots[folder["id"]].entry()
            if roots[folder["id"]].drive_id != folder["id"]:
                entry["path"] = [folder["name"]]
        else:
            entry = {
                "id": folder["id"],
                "drive": folder.get("driveId"),
                "path": [*location.path, folder["name"]],
                "restricted": location.restricted
                or bool(folder.get("inheritedPermissionsDisabled")),
            }
        _unqueue(state, {folder["id"]})
        _enqueue(state, entry)

    async def _locate(
        self,
        ctx: DriveContext,
        file: dict[str, Any],
        roots: dict[str, _Root],
        found: dict[str, dict[str, Any] | None],
    ) -> Location | None:
        """Where a file sits below a chosen folder, or None when it is outside all of them."""
        names: list[str] = []
        restricted = False
        current = file
        for _ in range(MAX_DEPTH):
            parents = current.get("parents") or []
            if not parents:
                return None
            parent_id = parents[0]
            if parent_id in roots:
                return Location((roots[parent_id].name, *reversed(names)), restricted)
            if parent_id not in found:
                response = await self._get(
                    ctx,
                    f"/files/{parent_id}",
                    {"fields": FOLDER_FIELDS, "supportsAllDrives": "true"},
                    allow=(404,),
                )
                found[parent_id] = None if response.status_code == 404 else response.json()
            parent = found[parent_id]
            if parent is None or parent.get("trashed"):
                return None
            restricted = restricted or bool(parent.get("inheritedPermissionsDisabled"))
            names.append(parent["name"])
            current = parent
        return None

    async def _roots(self, ctx: DriveContext) -> tuple[dict[str, _Root], dict[str, ConnectorError]]:
        """The chosen folders that can be read, and the problem with each of the others."""
        roots: dict[str, _Root] = {}
        problems: dict[str, ConnectorError] = {}
        for folder_id in ctx.config.folders:
            try:
                root = await self._root(ctx, folder_id)
            except PermissionLostError as error:
                problems[folder_id] = error
                continue
            roots[root.id] = root
        return roots, problems

    async def _root(self, ctx: DriveContext, folder_id: str) -> _Root:
        response = await self._get(
            ctx,
            f"/files/{folder_id}",
            {"fields": FOLDER_FIELDS, "supportsAllDrives": "true"},
            allow=(404,),
        )
        if response.status_code == 404:
            raise self._unreachable(ctx, folder_id)
        folder = response.json()
        name = folder.get("name") or folder_id
        if folder["mimeType"] != FOLDER:
            raise InvalidConfigurationError(
                f"'{name}' is a file, not a folder.",
                fix="Choose the folder that contains it, or remove it from the connection.",
            )
        if folder.get("trashed"):
            raise PermissionLostError(
                f"The folder '{name}' is in the trash.",
                fix="Restore it in Google Drive, or remove it from the connection.",
            )
        if folder["id"] == folder.get("driveId"):
            # The top folder of a shared drive has the id of the drive.
            drive = await self._get(ctx, f"/drives/{folder['id']}", {"fields": "id,name"})
            name = drive.json().get("name") or name
        return _Root(folder["id"], name, folder.get("driveId"), folder)

    def _unreachable(self, ctx: DriveContext, folder_id: str) -> PermissionLostError:
        if ctx.config.auth == "service_account" and not ctx.config.impersonate:
            email = service_account(ctx.secrets).email
            fix = (
                f"In Google Drive, share the folder with {email} (Viewer is enough), or add "
                f"{email} as a member of the shared drive. Then retry."
            )
        else:
            fix = (
                "Check the address of the folder, and that the Google account of the "
                "connection can open it in Google Drive."
            )
        return PermissionLostError(
            f"The folder {folder_id} does not exist or cannot be opened with the credentials "
            "of this connection.",
            fix=fix,
        )

    async def _start_token(self, ctx: DriveContext, feed: str) -> str:
        params = {"supportsAllDrives": "true"}
        if feed != MY_DRIVE:
            params["driveId"] = feed
        response = await self._get(ctx, "/changes/startPageToken", params)
        return response.json()["startPageToken"]

    async def _children(
        self, ctx: DriveContext, entry: Entry, token: str | None, *, fields: str | None = None
    ) -> dict[str, Any]:
        """One page of the content of a folder, folders first, by name."""
        query = f"'{entry['id']}' in parents and trashed = false"
        if entry.get("documents"):
            types = " or ".join(f"mimeType = '{kind}'" for kind in (FOLDER, *DOCUMENTS, OLD_WORD))
            query += f" and ({types})"
        params: dict[str, Any] = {
            "q": query,
            "orderBy": "folder,name",
            "pageSize": PAGE_SIZE,
            "fields": fields or f"nextPageToken,files({FILE_FIELDS})",
            **ALL_DRIVES,
        }
        if entry.get("drive"):
            params.update(corpora="drive", driveId=entry["drive"])
        if token:
            params["pageToken"] = token
        return (await self._get(ctx, "/files", params)).json()

    async def _pages(
        self, ctx: DriveContext, path: str, params: dict[str, Any]
    ) -> AsyncIterator[dict[str, Any]]:
        token = None
        while True:
            page = (
                await self._get(ctx, path, {**params, **({"pageToken": token} if token else {})})
            ).json()
            yield page
            token = page.get("nextPageToken")
            if not token:
                return

    def _wanted(self, ctx: DriveContext, file: dict[str, Any]) -> bool:
        setting = setting_for(file["mimeType"])
        return setting is not None and getattr(ctx.config, setting)

    async def _get(
        self, ctx: DriveContext, path: str, params: dict[str, Any], **kwargs: Any
    ) -> httpx.Response:
        return await self._drive.request(ctx, "GET", f"{DRIVE}{path}", params=params, **kwargs)


def _child(parent: Entry, folder: dict[str, Any]) -> Entry:
    return {
        "id": folder["id"],
        "drive": folder.get("driveId"),
        "path": [*parent["path"], folder.get("name") or "Untitled folder"],
        "restricted": parent["restricted"] or bool(folder.get("inheritedPermissionsDisabled")),
        **({"documents": True} if parent.get("documents") else {}),
    }


def _enqueue(state: dict[str, Any], entry: Entry) -> None:
    """Have a folder listed, after those already waiting."""
    state.setdefault("walk", {"queue": [], "page": None})["queue"].append(entry)


def _removals(state: dict[str, Any], removed: str) -> list[Event]:
    """The deletions for a file or folder that is gone, with every folder below it."""
    gone = _forget(state, removed)
    _unqueue(state, set(gone))
    return [ItemDelete(item) for item in gone]


def _forget(state: dict[str, Any], removed: str) -> list[str]:
    """A removed file or folder, with every folder known below it, dropped from the cursor.

    Deleting a folder that was never imported removes the files naming it as their parent.
    """
    below: dict[str, list[str]] = {}
    for child, parent in state["parents"].items():
        below.setdefault(parent, []).append(child)
    gone, queue = [], [removed]
    while queue:
        current = queue.pop(0)
        gone.append(current)
        state["folders"].pop(current, None)
        state["parents"].pop(current, None)
        queue.extend(below.get(current, []))
    return gone


def _unqueue(state: dict[str, Any], gone: set[str]) -> None:
    """Folders still to walk below removed ones are not walked."""
    walk = state.get("walk")
    if walk is None:
        return
    if walk["queue"] and walk["queue"][0]["id"] in gone:
        walk["page"] = None
        walk.pop("done", None)
    walk["queue"] = [entry for entry in walk["queue"] if entry["id"] not in gone]
    if not walk["queue"]:
        del state["walk"]


def _removed(problem: ConnectorError) -> PermissionLostError:
    """The problem with a chosen folder whose imported files were just removed."""
    return PermissionLostError(
        f"{problem.message} What Syna had imported from it was removed from Syna; it is "
        "imported again once the folder can be read.",
        fix=problem.fix,
    )


def _location(entry: Entry) -> Location:
    return Location(path=tuple(entry["path"]), restricted=entry["restricted"])


def _digest(folder: dict[str, Any]) -> str:
    """What, in a folder, changes the path or the access of everything below it."""
    state = [folder.get("name"), folder.get("parents"), folder.get("inheritedPermissionsDisabled")]
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()[:12]


def _folder_url(folder_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}"
