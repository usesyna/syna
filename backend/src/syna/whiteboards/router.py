"""Whiteboards: levels, trash, the scene, images, previews and the realtime endpoint."""

import hashlib
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, WebSocket, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history
from syna.auth.principal import Principal, PrincipalDep
from syna.config import get_settings
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.pages import realtime as pages_realtime
from syna.pages import references
from syna.pages.move_history import MoveHistory
from syna.pages.schemas import PageBacklink
from syna.pages.service import AgentRevision
from syna.permissions import ProjectAccess, require_project_role
from syna.storage import service as storage
from syna.storage.models import Attachment, AttachmentPurpose
from syna.storage.router import _reject_oversized_body
from syna.whiteboards import cards, document, preview, realtime, service
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.realtime import rooms
from syna.whiteboards.schemas import (
    WhiteboardCards,
    WhiteboardCreate,
    WhiteboardFile,
    WhiteboardImage,
    WhiteboardLevelChange,
    WhiteboardLevelUpdate,
    WhiteboardMove,
    WhiteboardMoved,
    WhiteboardOut,
    WhiteboardScene,
    WhiteboardSceneUpdate,
    WhiteboardTrashed,
    WhiteboardUpdate,
)
from syna.whiteboards.service import WhiteboardAccess
from syna.workspaces.models import Role

router = APIRouter(tags=["whiteboards"])


def _whiteboard(
    minimum: Role = Role.VIEWER, *, in_trash: bool | None = None
) -> Callable[..., Awaitable[WhiteboardAccess]]:
    """Dependency for routes with a ``whiteboard_id`` path parameter."""

    async def dependency(
        whiteboard_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> WhiteboardAccess:
        return await service.get_whiteboard(
            session, principal, whiteboard_id, minimum, in_trash=in_trash
        )

    return dependency


AsProjectMember = Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))]
AsProjectEditor = Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))]
Readable = Annotated[WhiteboardAccess, Depends(_whiteboard())]
Editable = Annotated[WhiteboardAccess, Depends(_whiteboard(Role.EDITOR, in_trash=False))]
Trashed = Annotated[WhiteboardAccess, Depends(_whiteboard(Role.EDITOR, in_trash=True))]
Purgeable = Annotated[WhiteboardAccess, Depends(_whiteboard(Role.ADMIN, in_trash=True))]


async def _out(
    session: AsyncSession, principal: Principal, whiteboard_id: uuid.UUID
) -> WhiteboardOut:
    """The whiteboard as the API returns it, read again so that it reflects the last change."""
    found = await service.get_whiteboard(session, principal, whiteboard_id)
    out = service.whiteboard_out(found)
    out.breadcrumbs = await service.breadcrumbs(session, principal, found.whiteboard)
    return out


# --- Whiteboards ------------------------------------------------------------


@router.get("/projects/{project_id}/whiteboards")
async def list_whiteboards(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep
) -> list[WhiteboardOut]:
    """The whiteboards of the project the caller can open, most recently changed first."""
    return await service.list_whiteboards(session, principal, access.project_id)


@router.post(
    "/projects/{project_id}/whiteboards",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409),
)
async def create_whiteboard(
    payload: WhiteboardCreate, access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> WhiteboardOut:
    """Create a whiteboard, at the top level of the project or under one of its pages.

    Its level defaults to the level of the page, or to the default level of the
    project. A page the caller cannot open, of another project or in the trash
    is 404 ``whiteboard.parent_not_found``; a database is 409
    ``whiteboard.parent_not_allowed``; a level below the page's is 409
    ``whiteboard.level_below_parent``.
    """
    board = await service.create_whiteboard(
        session,
        access,
        title=payload.title,
        icon=payload.icon,
        level_rank=payload.level_rank,
        parent_page_id=payload.parent_page_id,
        principal=principal,
    )
    await session.commit()
    return await _out(session, principal, board.id)


@router.get("/whiteboards/{whiteboard_id}")
async def get_whiteboard(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> WhiteboardOut:
    return await _out(session, principal, found.whiteboard.id)


@router.patch("/whiteboards/{whiteboard_id}")
async def update_whiteboard(
    payload: WhiteboardUpdate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> WhiteboardOut:
    """Rename the whiteboard or change its icon. Omitted fields are left as they are."""
    await service.update_whiteboard(session, found, payload)
    await session.commit()
    return await _out(session, principal, found.whiteboard.id)


@router.put("/whiteboards/{whiteboard_id}/level")
async def change_whiteboard_level(
    payload: WhiteboardLevelUpdate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> WhiteboardLevelChange:
    """Change the confidentiality level, or preview the change with ``dry_run``.

    Lowering lets more people open the whiteboard: it needs ``confirm_lowering`` and
    is recorded in the audit log with the number of people who gained access.
    """
    await rooms.flush(found.whiteboard.id)
    outcome, changed = await service.change_level(
        session,
        principal,
        found,
        payload.level_rank,
        confirm_lowering=payload.confirm_lowering,
        dry_run=payload.dry_run,
    )
    await session.commit()
    if changed:
        rooms.recheck([found.whiteboard.id])
    return outcome


@router.post("/whiteboards/{whiteboard_id}/move", responses=responses(404, 409))
async def move_whiteboard(
    payload: WhiteboardMove,
    found: Editable,
    principal: PrincipalDep,
    session: SessionDep,
    replay_ids: change_history.ReplayIds = None,
) -> WhiteboardMoved:
    """Move the whiteboard under a page or to the top level, in its project or another
    project of the same workspace, with its images.

    Under a page (``parent_page_id``, which the caller must be able to open, in
    the target project, not in the trash nor a database) it is placed before
    ``before_id`` or last, and raised to the page's level when that is higher.
    Another project needs the editor role there too. A move whose target
    readers would gain access (``move_change``) is previewed with ``dry_run``
    and needs ``confirm_widening`` and a browser session (409
    ``whiteboard.widening_confirmation_required`` with ``params.move_change``).
    Errors: 404 ``whiteboard.parent_not_found``, 409 ``whiteboard.parent_not_allowed``,
    409 ``whiteboard.before_not_sibling``.
    """
    whiteboard_id = found.whiteboard.id
    history = (
        MoveHistory(
            principal,
            whiteboard_id,
            "whiteboard",
            payload.undo_token,
            change_history.Replay(session, principal.user_id, replay_ids),
        )
        if not payload.dry_run and (payload.remember or payload.undo_token is not None)
        else None
    )
    moved, change = await service.move_whiteboard(
        session,
        principal,
        found,
        payload.project_id,
        parent_page_id=payload.parent_page_id,
        before_id=payload.before_id,
        dry_run=payload.dry_run,
        confirm_widening=payload.confirm_widening,
        history=history,
    )
    if payload.dry_run:
        await session.rollback()
    else:
        await session.commit()
    if moved:
        rooms.recheck([whiteboard_id])
    out = await _out(session, principal, whiteboard_id)
    return WhiteboardMoved(
        **out.model_dump(),
        applied=not payload.dry_run,
        move_change=change,
        undo_token=history.token if history else None,
        undo_replay=history.replay_id if history else None,
    )


@router.get("/whiteboards/{whiteboard_id}/backlinks")
async def list_whiteboard_backlinks(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> list[PageBacklink]:
    """The pages that embed the whiteboard (or cite its memory mirror) and the whiteboards
    that show it as a card, among the ones the caller can open, most recently changed first.
    Empty while the whiteboard is in the trash."""
    linking = await references.backlinks_of(session, principal, found.whiteboard)
    boards = await cards.boards_showing(session, principal, found.whiteboard)
    return sorted(
        [
            *(
                PageBacklink(
                    id=page.id,
                    project_id=page.project_id,
                    kind=page.kind,
                    title=page.title,
                    icon=page.icon,
                    level_rank=page.level_rank,
                    updated_at=page.updated_at,
                )
                for page in linking
            ),
            *(cards.backlink(board) for board in boards),
        ],
        key=lambda backlink: backlink.updated_at,
        reverse=True,
    )


@router.get("/whiteboards/{whiteboard_id}/cards")
async def list_whiteboard_cards(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> WhiteboardCards:
    """What each card of the whiteboard stands for, as the caller may see it.

    Each target once, from the scene as stored, including what connected editors
    drew until now. A target the caller cannot open, of another workspace or that
    does not exist answers ``restricted`` with nothing but the kind and id the card
    holds; one in a trash the caller can read answers ``removed``. At most
    ``limits.WHITEBOARD_CARDS_RESOLVED`` targets are resolved (``truncated``).
    """
    await rooms.flush(found.whiteboard.id)
    return await cards.resolve(session, principal, found.whiteboard)


# --- Trash ------------------------------------------------------------------


@router.delete("/whiteboards/{whiteboard_id}", status_code=status.HTTP_204_NO_CONTENT)
async def trash_whiteboard(found: Editable, session: SessionDep) -> None:
    """Move the whiteboard to the trash, where it stays for 30 days."""
    await service.trash_whiteboard(session, found)
    await session.commit()
    rooms.recheck([found.whiteboard.id])


@router.post("/whiteboards/{whiteboard_id}/restore")
async def restore_whiteboard(
    found: Trashed, principal: PrincipalDep, session: SessionDep
) -> WhiteboardOut:
    """Take the whiteboard out of the trash."""
    await service.restore_whiteboard(session, found)
    await session.commit()
    return await _out(session, principal, found.whiteboard.id)


@router.post("/whiteboards/{whiteboard_id}/purge", status_code=status.HTTP_204_NO_CONTENT)
async def purge_whiteboard(found: Purgeable, session: SessionDep) -> None:
    """Delete a trashed whiteboard for good, with the images uploaded for it."""
    await service.purge_whiteboard(session, found)
    await session.commit()


@router.get("/projects/{project_id}/whiteboard-trash")
async def list_trashed_whiteboards(
    access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> list[WhiteboardTrashed]:
    """Trashed whiteboards of the project, newest first."""
    return await service.list_trash(session, principal, access.project_id)


# --- Scene ------------------------------------------------------------------


async def _scene(session: SessionDep, found: WhiteboardAccess) -> WhiteboardScene:
    row = (
        await session.execute(
            service.visible_whiteboards(found.principal)
            .with_only_columns(Whiteboard.version, Whiteboard.content_json)
            .where(Whiteboard.id == found.whiteboard.id)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "whiteboard.not_found", "Whiteboard not found")
    scene = row.content_json or {"elements": [], "files": {}}
    scene_hash = document.scene_hash(scene)
    scene = await cards.visible_scene(
        session, found.principal, found.whiteboard.workspace_id, scene
    )
    return WhiteboardScene(
        version=row.version,
        scene_hash=scene_hash,
        elements=scene["elements"],
        files=scene["files"],
    )


@router.get("/whiteboards/{whiteboard_id}/scene")
async def get_whiteboard_scene(found: Readable, session: SessionDep) -> WhiteboardScene:
    """The scene as stored, including what connected editors drew until now.

    For export and for clients that do not join the realtime session. The shape of
    the elements is the one of Excalidraw; images are references (see ``files``).
    """
    await rooms.flush(found.whiteboard.id)
    return await _scene(session, found)


@router.put("/whiteboards/{whiteboard_id}/scene")
async def replace_whiteboard_scene(
    payload: WhiteboardSceneUpdate, found: Editable, session: SessionDep
) -> WhiteboardScene:
    """Replace the whole scene: for import, templates and scripts.

    ``base_version`` is the version the caller read: when the content changed
    since, nothing is written and the answer is 409. Connected editors see the new
    scene at once. Every element needs a unique ``id`` and a ``type``.
    """
    ids = [element.get("id") for element in payload.elements]
    if not all(isinstance(element_id, str) and element_id for element_id in ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Every element needs an id")
    if len(set(ids)) != len(ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Element ids must be unique")
    if not all(isinstance(element.get("type"), str) for element in payload.elements):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Every element needs a type")
    for index, element in enumerate(payload.elements):
        problem = document.element_problem(element)
        if problem is not None:
            field, reason = problem
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "whiteboard.invalid_element",
                f"Element {index}: {field} {reason}",
                params={"index": index, "field": field},
            )
    files = {
        file_id: file.model_dump(mode="json", by_alias=True)
        for file_id, file in payload.files.items()
    }
    if not document.storable(files):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "whiteboard.invalid_files",
            "The files hold text JSON cannot hold",
        )
    found = await service.lock_for_content(session, found)
    try:
        await rooms.replace_scene(
            found.whiteboard.id,
            payload.elements,
            files,
            base_version=payload.base_version,
            editor_id=found.access.user_id,
            agent_revision=session.info.get(AgentRevision),
        )
    except pages_realtime.VersionConflict as conflict:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"The whiteboard changed since version {payload.base_version}: it is now at "
            f"version {conflict.version}. Read it again before writing.",
        ) from conflict
    except realtime.SceneTooLarge as too_large:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"The scene is larger than the limit of {get_settings().realtime_max_document_bytes} "
            "bytes: upload images instead of embedding them",
        ) from too_large
    except pages_realtime.PageGone as gone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Whiteboard not found") from gone
    return await _scene(session, found)


# --- Images -----------------------------------------------------------------


@router.post(
    "/whiteboards/{whiteboard_id}/images",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_reject_oversized_body)],
)
async def upload_whiteboard_image(
    file: UploadFile, found: Editable, session: SessionDep
) -> WhiteboardImage:
    """Upload an image for the scene, at the level of the whiteboard.

    Answers with the reference to put in the ``files`` of the document under the
    ``fileId`` of the image element. The image is read from ``url``.
    """
    content_type = storage.safe_content_type(file.content_type)
    if content_type not in preview.IMAGE_TYPES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only PNG, JPEG, GIF, WebP and SVG images"
        )
    attachment = await storage.create_attachment(
        session,
        found.access,
        file,
        file_name=file.filename,
        content_type=content_type,
        level_rank=found.whiteboard.level_rank,
        purpose=AttachmentPurpose.WHITEBOARD,
    )
    await service.add_image(session, found, attachment)
    await session.commit()
    return _image_out(attachment)


@router.post("/whiteboards/{whiteboard_id}/images/{attachment_id}/copy", status_code=201)
async def copy_whiteboard_image(
    attachment_id: uuid.UUID, found: Editable, session: SessionDep
) -> WhiteboardImage:
    """Copy an attachment that the readers of the whiteboard can open."""
    attachment = await service.copy_image(session, found, attachment_id)
    await session.commit()
    return _image_out(attachment)


def _image_out(attachment: Attachment) -> WhiteboardImage:
    return WhiteboardImage(
        attachment_id=attachment.id,
        size_bytes=attachment.size_bytes,
        url=f"/api/v1/attachments/{attachment.id}/content",
        file=WhiteboardFile(
            attachment_id=attachment.id,
            mime_type=attachment.content_type,
            created=int(datetime.now(UTC).timestamp() * 1000),
        ),
    )


# --- Preview ----------------------------------------------------------------


_PNG = b"\x89PNG\r\n\x1a\n"


def _is_preview(data: bytes, content_type: str) -> bool:
    """Whether the bytes are what the content type says, by their first bytes."""
    if content_type == "image/png":
        return data.startswith(_PNG)
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return b"<svg" in head and head.startswith((b"<svg", b"<?xml", b"<!--", b"<!doctype svg"))


@router.put(
    "/whiteboards/{whiteboard_id}/preview",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(409),
)
async def put_whiteboard_preview(
    request: Request,
    found: Editable,
    session: SessionDep,
    version: int,
    scene_hash: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
) -> None:
    """Store the preview for the matching scene: a PNG or an SVG, at most 512 KiB."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in service.PREVIEW_TYPES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "The preview is a PNG or an SVG image"
        )
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > service.PREVIEW_MAX_BYTES:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"The preview is larger than the limit of {service.PREVIEW_MAX_BYTES} bytes",
            )
    if not _is_preview(bytes(data), content_type):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The body is not a valid image of that type"
        )
    await service.set_preview(
        session,
        found,
        data=bytes(data),
        content_type=content_type,
        version=version,
        scene_hash=scene_hash,
    )
    await session.commit()


@router.get(
    "/whiteboards/{whiteboard_id}/preview",
    response_class=Response,
    responses={200: {"content": {"image/png": {}, "image/svg+xml": {}}}},
)
async def get_whiteboard_preview(
    request: Request, found: Readable, session: SessionDep, outline: bool = False
) -> Response:
    """The preview image of the whiteboard, for whoever can open it.

    Also what a page shows for an embedded whiteboard. The answer carries an
    ``ETag`` of the image: a browser keeps it privately and revalidates it on
    every use (``If-None-Match`` answers 304 when it did not change), so access
    is checked every time and nobody else is served it.
    """
    preview = await service.get_preview(session, found, outline=outline)
    if preview is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This whiteboard has no preview")
    data, content_type = preview
    etag = f'"{hashlib.sha256(data).hexdigest()[:32]}"'
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src data:; sandbox",
        "Cache-Control": "private, no-cache",
        "ETag": etag,
    }
    if etag in {tag.strip() for tag in request.headers.get("if-none-match", "").split(",")}:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(data, media_type=content_type, headers=headers)


# --- Realtime ---------------------------------------------------------------


@router.websocket("/realtime/whiteboards/{whiteboard_id}")
async def collaborate_on_whiteboard(websocket: WebSocket, whiteboard_id: uuid.UUID) -> None:
    """Yjs sync and awareness for one whiteboard, as spoken by the ``y-websocket`` provider."""
    await realtime.serve(websocket, whiteboard_id)
