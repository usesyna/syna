"""The whiteboard tools of the MCP server: find, read, organise and draw on boards.

Each tool does what the whiteboard API lets the same token do, through
``syna.whiteboards.service`` and its checks: reading needs a board the token
can open, everything else a read-write token and the editor role in its
project. Nothing about who can read a board is offered: no level change, no
sharing, and a move that widens the audience is refused with the API's
``whiteboard.widening_confirmation_required`` (only a person at a browser
confirms it). Purging is left to the people of the workspace.

Drawing goes through the realtime room of the board, like a page update: people
who have the board open receive the change as an ordinary edit, the document
size guard applies, and the memory mirror follows as after any edit. The
conflict rule is per element, not per board (a board's version moves every few
seconds while people draw): adding needs no version, and a change or a deletion
fails as a whole with ``whiteboard.element_not_found`` when one of its elements
is gone. A change rewrites only the fields it names, on the element as it is at
that moment. The preview image is drawn by the web app of the next person who
edits the board; the server does not draw it.

What an agent writes is the small element model of :mod:`syna.mcp.drawing`,
never Excalidraw JSON: no images, links or embedded content.
"""

import json
import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal, Self

from pycrdt import Doc
from pydantic import AliasChoices, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.db import after_outer_commit
from syna.icons import StandardIcon
from syna.mcp import content
from syna.mcp.drawing import (
    FILLS,
    STROKES,
    TEXT_SIZES,
    Board,
    Node,
    Spec,
    describe,
    describe_line,
    layout,
    new_id,
)
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    LevelRank,
    Names,
    Outcome,
    Title,
    ToolError,
    _audit_write,
    _lines,
    _room_write,
    _with_icon,
    agent_revision,
    tool,
)
from syna.pages.realtime import DocumentTooLarge, PageGone
from syna.permissions import Role
from syna.whiteboards import service
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.realtime import rooms
from syna.whiteboards.schemas import WhiteboardUpdate
from syna.whiteboards.service import WhiteboardAccess

type Json = dict[str, Any]

# Bounds of what one call reads or writes.
MAX_LISTED = 200
MAX_READ_ELEMENTS = 500
READ_TEXT_MAX_CHARS = 20_000
MAX_NEW_ELEMENTS = 100
MAX_CHANGES = 100
MAX_DELETIONS = 200
MAX_DIAGRAM_NODES = 60
MAX_DIAGRAM_EDGES = 120
MAX_ELEMENT_TEXT = 2_000

ElementId = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
    Field(description="The id of an element, as get_whiteboard lists it."),
]
Coordinate = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
Size = Annotated[float, Field(gt=0, le=100_000)]
ElementText = Annotated[str, StringConstraints(max_length=MAX_ELEMENT_TEXT)]
Stroke = Literal[tuple(STROKES)]  # type: ignore[valid-type]
Fill = Literal[tuple(FILLS)]  # type: ignore[valid-type]
NodeColour = Literal[tuple(name for name in FILLS if name in STROKES)]  # type: ignore[valid-type]
COLOURS_HELP = (
    f"Colours by name. stroke: {', '.join(STROKES)}. fill: {', '.join(FILLS)}; a stroke is the "
    "strong shade of its colour, a fill the light one."
)


class PointArg(Arguments):
    x: Coordinate
    y: Coordinate


Endpoint = Annotated[
    ElementId | PointArg,
    Field(
        description="An element id (or the ref of an element added in the same call), or a "
        "point {x, y}."
    ),
]


def _point(value: str | PointArg | None) -> str | tuple[float, float] | None:
    return (value.x, value.y) if isinstance(value, PointArg) else value


def _summary(board: Whiteboard, names: Names) -> Json:
    return {
        "id": board.id,
        "uri": content.whiteboard_uri(board.id),
        "title": board.title,
        "icon": board.icon,
        **names.where(board.workspace_id, board.project_id),
        "parent_page_id": board.readable_parent_id,
        "level": names.level(board.workspace_id, board.level_rank),
        "version": board.version,
        "updated_at": board.updated_at,
        "untrusted": True,
    }


def _line(board: Whiteboard, names: Names) -> str:
    where = names.place(board.workspace_id, board.project_id)
    under = f", under page {board.readable_parent_id}" if board.readable_parent_id else ""
    level = names.level_name(board.workspace_id, board.level_rank)
    title = _with_icon(board.icon, board.title or "(untitled)")
    return f"{title} [whiteboard, {where}{under}, {level}] " + (content.whiteboard_uri(board.id))


async def _names(call: Call, board: Whiteboard) -> Names:
    return await Names.load(call.session, [board.workspace_id], [board.project_id])


async def _fresh(call: Call, whiteboard_id: uuid.UUID) -> Whiteboard:
    """The board as it is now, after a change made in this transaction."""
    found = await service.get_whiteboard(call.session, call.principal, whiteboard_id)
    return found.whiteboard


def _recheck_after_commit(call: Call, whiteboard_id: uuid.UUID) -> None:
    """People who have the board open are checked again once the change is committed."""
    after_outer_commit(
        call.session,
        f"whiteboards-recheck:{whiteboard_id}",
        lambda: rooms.recheck([whiteboard_id]),
    )


# --- Finding and reading -------------------------------------------------------


class ListWhiteboards(Arguments):
    project_id: Id
    trash: bool = Field(
        default=False,
        description="List the boards in the trash instead (editor role), to restore one.",
    )
    offset: int = Field(
        default=0, ge=0, le=100_000, description="next_offset of the previous call."
    )
    limit: int = Field(default=100, ge=1, le=MAX_LISTED)


@tool(
    "list_whiteboards",
    ListWhiteboards,
    target="project",
    description=(
        "List the whiteboards of a project that you can open, at its top level and under its "
        "pages (parent_page_id), most recently changed first; with trash, the ones in its "
        "trash. Read one with get_whiteboard. Boards also turn up in search (whiteboard_id) "
        "and among the children of a page in list_pages."
    ),
)
async def list_whiteboards(call: Call, args: ListWhiteboards) -> Outcome:
    minimum = Role.EDITOR if args.trash else Role.VIEWER
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, minimum
    )
    names = await Names.load(call.session, [access.workspace_id], [access.project_id])
    out, lines = [], []
    if args.trash:
        trashed = await service.list_trash(call.session, call.principal, access.project_id)
        window = trashed[args.offset : args.offset + args.limit]
        more = len(trashed) > args.offset + args.limit
        for item in window:
            out.append(
                {
                    "id": item.id,
                    "uri": content.whiteboard_uri(item.id),
                    "title": item.title,
                    "icon": item.icon,
                    "level": names.level(access.workspace_id, item.level_rank),
                    "trashed_at": item.trashed_at,
                    "purge_at": item.purge_at,
                    "untrusted": True,
                }
            )
            title = _with_icon(item.icon, item.title or "(untitled)")
            lines.append(
                f"- {title} [trashed {item.trashed_at:%Y-%m-%d}, deleted "
                f"for good {item.purge_at:%Y-%m-%d}] {content.whiteboard_uri(item.id)}"
            )
    else:
        boards = await service.list_whiteboards(call.session, call.principal, access.project_id)
        window = boards[args.offset : args.offset + args.limit]
        more = len(boards) > args.offset + args.limit
        for board in window:
            out.append(
                {
                    "id": board.id,
                    "uri": content.whiteboard_uri(board.id),
                    "title": board.title,
                    "icon": board.icon,
                    "parent_page_id": board.parent_page_id,
                    "level": names.level(access.workspace_id, board.level_rank),
                    "version": board.version,
                    "updated_at": board.updated_at,
                    "untrusted": True,
                }
            )
            under = f", under page {board.parent_page_id}" if board.parent_page_id else ""
            level = names.level_name(access.workspace_id, board.level_rank)
            title = _with_icon(board.icon, board.title or "(untitled)")
            lines.append(f"- {title} [{level}{under}] {content.whiteboard_uri(board.id)}")
    next_offset = args.offset + args.limit if more else None
    if next_offset is not None:
        lines.append(f"(More: call again with offset={next_offset}.)")
    header = "Whiteboards in the trash:" if args.trash else "Whiteboards:"
    empty = "No whiteboard here that you can open."
    return Outcome(
        {"whiteboards": out, "project_id": access.project_id, "next_offset": next_offset},
        _lines(header, lines, empty),
    )


class GetWhiteboard(Arguments):
    whiteboard_id: Id = Field(validation_alias=AliasChoices("whiteboard_id", "id"))
    offset: int = Field(
        default=0, ge=0, le=1_000_000, description="next_offset of the previous call."
    )
    limit: int = Field(default=200, ge=1, le=MAX_READ_ELEMENTS)


@tool(
    "get_whiteboard",
    GetWhiteboard,
    target="whiteboard",
    description=(
        "Read a whiteboard: its title, where it sits, its level and version, and its elements "
        "back to front, each with its id, kind (rectangle, ellipse, diamond, text, sticky, "
        "arrow, line, frame, or other for what you cannot change), position, size, text, "
        "colours, what an arrow connects (from, to) and its frame. The first call also returns "
        "the board's text top to bottom; a large board continues with next_offset."
    ),
)
async def get_whiteboard(call: Call, args: GetWhiteboard) -> Outcome:
    found = await service.get_whiteboard(call.session, call.principal, args.whiteboard_id)
    await rooms.flush(found.whiteboard.id)
    row = (
        await call.session.execute(
            select(Whiteboard.version, Whiteboard.content_json, Whiteboard.content_text).where(
                Whiteboard.id == found.whiteboard.id
            )
        )
    ).one()
    board = found.whiteboard
    names = await _names(call, board)
    crumbs = await service.breadcrumbs(call.session, call.principal, board)
    elements = describe((row.content_json or {}).get("elements") or [])
    window = elements[args.offset : args.offset + args.limit]
    next_offset = args.offset + args.limit if len(elements) > args.offset + args.limit else None
    text = (row.content_text or "") if args.offset == 0 else None
    data: Json = {
        "whiteboard": {
            **_summary(board, names),
            "version": row.version,
            "path": [{"id": crumb.id, "title": crumb.title} for crumb in crumbs],
            "in_trash": board.trashed_at is not None,
            "can_edit": found.access.role.at_least(Role.EDITOR) and board.trashed_at is None,
        },
        "elements": window,
        "element_count": len(elements),
        "next_offset": next_offset,
    }
    if text is not None:
        data["text"] = text[:READ_TEXT_MAX_CHARS]
        data["text_truncated"] = len(text) > READ_TEXT_MAX_CHARS
    path = " / ".join([*(crumb.title or "(untitled)" for crumb in crumbs), board.title])
    lines = [
        f"# {_with_icon(board.icon, board.title or '(untitled)')}",
        f"[whiteboard, {names.place(board.workspace_id, board.project_id)}, "
        f"{names.level_name(board.workspace_id, board.level_rank)}, version {row.version}"
        f"{', in the trash' if board.trashed_at else ''}] {content.whiteboard_uri(board.id)}",
        f"Path: {path}",
        "",
        f"Elements {args.offset + 1}-{args.offset + len(window)} of {len(elements)}:"
        if window
        else "No element here.",
        *(describe_line(entry) for entry in window),
    ]
    if next_offset is not None:
        lines.append(f"(More elements: call again with offset={next_offset}.)")
    if text:
        lines += ["", "Text, top to bottom:", data["text"]]
        if data["text_truncated"]:
            lines.append(
                f"(Text cut at {READ_TEXT_MAX_CHARS} characters: the elements hold it all.)"
            )
    return Outcome(data, "\n".join(lines))


# --- Creating and organising ------------------------------------------------------


class CreateWhiteboard(Arguments):
    project_id: Id
    title: Title
    icon: StandardIcon | None = Field(default=None, description="A standard emoji.")
    parent_id: Id | None = Field(
        default=None,
        description="Put it under this page of the project (not a database). Omit for the top "
        "level of the project.",
    )
    level_rank: LevelRank | None = Field(
        default=None,
        description="Rank of its confidentiality level: never below the page it is under, never "
        "above your clearance. Omit it to use the page's, or the project default at the top "
        "level.",
    )


@tool(
    "create_whiteboard",
    CreateWhiteboard,
    target="project",
    writes=True,
    replay={
        "whiteboard": {
            "id": "whiteboard",
            "workspace": {"id": "workspace"},
            "project": {"id": "project"},
            "parent_page_id": "page",
        }
    },
    description=(
        "Create an empty whiteboard in a project where you can write, at its top level or under "
        "one of its pages. Draw on it with add_whiteboard_elements or add_whiteboard_diagram. "
        "Listings in Syna show it without a preview until a person next edits it: the server "
        "draws none."
    ),
)
async def create_whiteboard(call: Call, args: CreateWhiteboard) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    board = await service.create_whiteboard(
        call.session,
        access,
        title=args.title,
        icon=args.icon,
        level_rank=args.level_rank,
        parent_page_id=args.parent_id,
        principal=call.principal,
    )
    await _audit_write(
        call, workspace_id=board.workspace_id, target_type="whiteboard", target_id=board.id
    )
    board = await _fresh(call, board.id)
    names = await _names(call, board)
    return Outcome(
        {"whiteboard": _summary(board, names)}, f"Created the whiteboard: {_line(board, names)}"
    )


class RenameWhiteboard(Arguments):
    whiteboard_id: Id
    title: Title


@tool(
    "rename_whiteboard",
    RenameWhiteboard,
    target="whiteboard",
    writes=True,
    description="Give a whiteboard you can edit a new title.",
)
async def rename_whiteboard(call: Call, args: RenameWhiteboard) -> Outcome:
    found = await service.get_whiteboard(
        call.session, call.principal, args.whiteboard_id, Role.EDITOR, in_trash=False
    )
    await service.update_whiteboard(call.session, found, WhiteboardUpdate(title=args.title))
    await _audit_write(
        call,
        workspace_id=found.whiteboard.workspace_id,
        target_type="whiteboard",
        target_id=args.whiteboard_id,
    )
    board = await _fresh(call, args.whiteboard_id)
    names = await _names(call, board)
    return Outcome({"whiteboard": _summary(board, names)}, f"Renamed: {_line(board, names)}")


class SetWhiteboardIcon(Arguments):
    whiteboard_id: Id
    icon: StandardIcon | None = Field(
        default=None, description="A standard emoji, or null to remove it."
    )


@tool(
    "set_whiteboard_icon",
    SetWhiteboardIcon,
    target="whiteboard",
    writes=True,
    description="Set or remove the emoji icon of a whiteboard you can edit.",
)
async def set_whiteboard_icon(call: Call, args: SetWhiteboardIcon) -> Outcome:
    found = await service.get_whiteboard(
        call.session, call.principal, args.whiteboard_id, Role.EDITOR, in_trash=False
    )
    await service.update_whiteboard(call.session, found, WhiteboardUpdate(icon=args.icon))
    await _audit_write(
        call,
        workspace_id=found.whiteboard.workspace_id,
        target_type="whiteboard",
        target_id=args.whiteboard_id,
    )
    board = await _fresh(call, args.whiteboard_id)
    names = await _names(call, board)
    return Outcome(
        {"whiteboard": _summary(board, names)}, f"Updated the icon: {_line(board, names)}"
    )


class MoveWhiteboard(Arguments):
    whiteboard_id: Id
    parent_id: Id | None = Field(
        default=None,
        description="The page to put it under, in the target project. Omit for the top level.",
    )
    project_id: Id | None = Field(
        default=None, description="Another project of the same workspace. Omit to stay."
    )
    before_id: Id | None = Field(
        default=None,
        description="Under a page: the sub-page or board to place it before. Omit to place it "
        "last.",
    )


@tool(
    "move_whiteboard",
    MoveWhiteboard,
    target="whiteboard",
    writes=True,
    description=(
        "Move a whiteboard under a page or to the top level, in its project or another one of "
        "the workspace where you can write. Under a more confidential page it takes the page's "
        "level. A move that lets more people read it is refused with "
        "whiteboard.widening_confirmation_required: only a person can confirm it, in Syna."
    ),
)
async def move_whiteboard(call: Call, args: MoveWhiteboard) -> Outcome:
    found = await service.get_whiteboard(
        call.session, call.principal, args.whiteboard_id, Role.EDITOR, in_trash=False
    )
    origin = (found.whiteboard.project_id, found.whiteboard.parent_page_id)
    moved, _ = await service.move_whiteboard(
        call.session,
        call.principal,
        found,
        args.project_id,
        parent_page_id=args.parent_id,
        before_id=args.before_id,
    )
    if moved:
        _recheck_after_commit(call, args.whiteboard_id)
    await _audit_write(
        call,
        workspace_id=found.whiteboard.workspace_id,
        target_type="whiteboard",
        target_id=args.whiteboard_id,
        from_project_id=origin[0],
        from_parent_page_id=origin[1],
    )
    board = await _fresh(call, args.whiteboard_id)
    names = await _names(call, board)
    return Outcome({"whiteboard": _summary(board, names)}, f"Moved: {_line(board, names)}")


class WhiteboardRef(Arguments):
    whiteboard_id: Id


@tool(
    "trash_whiteboard",
    WhiteboardRef,
    target="whiteboard",
    writes=True,
    description=(
        "Move a whiteboard you can edit to the trash of its project, where it stays for 30 days "
        "before it is deleted for good; restore_whiteboard takes it back."
    ),
)
async def trash_whiteboard(call: Call, args: WhiteboardRef) -> Outcome:
    found = await service.get_whiteboard(
        call.session, call.principal, args.whiteboard_id, Role.EDITOR, in_trash=False
    )
    await service.trash_whiteboard(call.session, found)
    _recheck_after_commit(call, args.whiteboard_id)
    await _audit_write(
        call,
        workspace_id=found.whiteboard.workspace_id,
        target_type="whiteboard",
        target_id=args.whiteboard_id,
    )
    names = await _names(call, found.whiteboard)
    return Outcome(
        {"whiteboard": _summary(found.whiteboard, names), "in_trash": True},
        f"Moved to the trash: {_line(found.whiteboard, names)}",
    )


@tool(
    "restore_whiteboard",
    WhiteboardRef,
    target="whiteboard",
    writes=True,
    description=(
        "Take a whiteboard out of the trash (list_whiteboards with trash lists them). When the "
        "page it was under is still in the trash, it comes back at the top level of its project."
    ),
)
async def restore_whiteboard(call: Call, args: WhiteboardRef) -> Outcome:
    found = await service.get_whiteboard(
        call.session, call.principal, args.whiteboard_id, Role.EDITOR, in_trash=True
    )
    await service.restore_whiteboard(call.session, found)
    await _audit_write(
        call,
        workspace_id=found.whiteboard.workspace_id,
        target_type="whiteboard",
        target_id=args.whiteboard_id,
    )
    board = await _fresh(call, args.whiteboard_id)
    names = await _names(call, board)
    return Outcome({"whiteboard": _summary(board, names)}, f"Restored: {_line(board, names)}")


# --- Drawing ---------------------------------------------------------------------


async def _draw[T](
    call: Call,
    whiteboard_id: uuid.UUID,
    change: Callable[[Board], T],
    ids: Callable[[T], Json] | None = None,
) -> Json:
    """Change the elements of a board through its room, as one edit; returns what to report.

    ``change`` runs on the document as it is at that moment, under the room's lock: what it
    checks still holds when the change is written. A refusal leaves the board as it was.
    ``ids`` picks the ids of what ``change`` made from what it returned: once the room
    committed it, the call answers with the board's id and version and those ids only,
    whatever fails after, and keeps them for a retry with the call's key in the room's
    transaction. With a key, the room shows the change only once it is committed with it: a
    call lost before leaves nothing in the room for a later save to write besides its retry.
    """
    found: WhiteboardAccess = await service.get_whiteboard(
        call.session, call.principal, whiteboard_id, Role.EDITOR, in_trash=False
    )
    found = await service.lock_for_content(call.session, found)
    result: dict[str, Any] = {}

    def write(doc: Doc) -> bool:
        board = Board(doc)
        result["value"] = change(board)
        result["written"] = board.save()
        return bool(result["written"])

    async def draft(_: AsyncSession, doc: Doc) -> None:
        write(doc)

    keyed = call.idempotency_key is not None
    try:
        version, changed = await _room_write(
            call,
            rooms,
            found.whiteboard.id,
            None if keyed else write,
            draft_change=draft if keyed else None,
            workspace_id=found.whiteboard.workspace_id,
            target_type="whiteboard",
            editor_id=found.access.user_id,
            agent_revision=agent_revision(call),
            metadata=lambda: {
                "elements": len(result["written"]),
                "derived_elements": result["written"],
            },
            committed_result=None
            if ids is None
            # From the argument: the call's rows may be expired or detached by then.
            else lambda version: _drawn(whiteboard_id, version, ids(result["value"])),
        )
    except DocumentTooLarge as too_large:
        raise ToolError(
            "whiteboard.too_large", f"The whiteboard would be too large: {too_large}"
        ) from None
    except PageGone:
        raise ToolError("whiteboard.not_found", "Whiteboard not found") from None
    if not changed:
        # Nothing reached the room: the call is audited like any other write.
        await _audit_write(
            call,
            workspace_id=found.whiteboard.workspace_id,
            target_type="whiteboard",
            target_id=found.whiteboard.id,
            elements=0,
        )
    names = await _names(call, found.whiteboard)
    summary = {**_summary(found.whiteboard, names), "version": version}
    return {"whiteboard": summary, "value": result["value"]}


def _drawn(whiteboard_id: uuid.UUID, version: int, ids: Json) -> Outcome:
    """What a drawing the room committed answers with when what follows fails: the board's
    id and version and the ids it made, nothing the caller named them with."""
    return Outcome(
        {"whiteboard": {"id": str(whiteboard_id), "version": version}, **ids},
        f"Drew on the whiteboard {content.whiteboard_uri(whiteboard_id)} (now version "
        f"{version}). Its ids: {json.dumps(ids)}",
    )


ELEMENT_KIND_HELP = (
    "rectangle, ellipse, diamond: a shape with an optional label (text). sticky: a coloured "
    "note with text. text: words on the board. arrow, line: from and to an element or a point; "
    "an arrow stays attached to the elements it connects and may have a label. frame: a "
    "titled region (text) holding elements."
)


class NewElement(Arguments):
    kind: Literal["rectangle", "ellipse", "diamond", "text", "sticky", "arrow", "line", "frame"]
    ref: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Your name for it in this call, to point arrows at it or put it in a frame "
        "added in the same call.",
    )
    x: Coordinate | None = Field(
        default=None,
        description="Left edge. Required except for arrows, lines and frames "
        "drawn around what they contain.",
    )
    y: Coordinate | None = Field(default=None, description="Top edge (y grows downwards).")
    width: Size | None = Field(default=None, description="Omit to fit the text.")
    height: Size | None = None
    text: ElementText | None = Field(
        default=None,
        description="A text's words, the label of a shape, sticky or arrow, a frame's title.",
    )
    stroke: Stroke | None = None
    fill: Fill | None = Field(default=None, description="Shapes and stickies (default yellow).")
    text_size: Literal[tuple(TEXT_SIZES)] | None = Field(  # type: ignore[valid-type]
        default=None, description="Texts only."
    )
    from_: Endpoint | None = Field(default=None, alias="from")
    to: Endpoint | None = None
    frame: ElementId | None = Field(
        default=None, description="A frame (id, or ref of one added in the same call) to put it in."
    )
    contains: list[ElementId] = Field(
        default_factory=list,
        max_length=MAX_NEW_ELEMENTS,
        description="Frames: the elements (ids or refs) to put inside it.",
    )

    @model_validator(mode="after")
    def _fits_its_kind(self) -> Self:
        given = {name for name in self.model_fields_set if getattr(self, name) not in (None, [])}
        linear = self.kind in ("arrow", "line")
        allowed = {"kind", "ref", "stroke", "frame"}
        if linear:
            allowed |= {"from_", "to"} | ({"text"} if self.kind == "arrow" else set())
        elif self.kind == "text":
            allowed |= {"x", "y", "text", "text_size"}
        elif self.kind == "frame":
            allowed = {"kind", "ref", "x", "y", "width", "height", "text", "contains"}
        else:
            allowed |= {"x", "y", "width", "height", "text", "fill"}
        extra = given - allowed
        if extra:
            fields = ", ".join(sorted("from" if name == "from_" else name for name in extra))
            raise ValueError(f"a {self.kind} does not take {fields}")
        if linear and (self.from_ is None or self.to is None):
            raise ValueError(f"a {self.kind} needs from and to")
        if self.kind == "text" and not (self.text or "").strip():
            raise ValueError("a text needs text")
        if not linear and self.kind != "frame" and (self.x is None or self.y is None):
            raise ValueError(f"a {self.kind} needs x and y")
        return self


class AddElements(Arguments):
    whiteboard_id: Id
    elements: list[NewElement] = Field(
        min_length=1, max_length=MAX_NEW_ELEMENTS, description=ELEMENT_KIND_HELP
    )


@tool(
    "add_whiteboard_elements",
    AddElements,
    target="whiteboard",
    writes=True,
    replay={"whiteboard": {"id": "whiteboard"}, "created": [{"id": "part"}]},
    description=(
        "Draw elements on a whiteboard you can edit, on top of what is there, in one change. "
        "It needs no base_version. Kinds and fields are in the schema. "
        + COLOURS_HELP
        + " Returns the id of each element (with your ref)."
    ),
)
async def add_whiteboard_elements(call: Call, args: AddElements) -> Outcome:
    refs = [element.ref for element in args.elements if element.ref]
    if len(set(refs)) != len(refs):
        raise ToolError("request.invalid", "Each ref names one element of the call")

    def change(board: Board) -> list[Json]:
        ids = {element.ref: new_id() for element in args.elements if element.ref}

        def resolve(value: Any) -> Any:
            value = _point(value)
            return ids.get(value, value) if isinstance(value, str) else value

        created: list[tuple[NewElement, Json]] = []
        # Frames lowest, then shapes and texts, then what connects them.
        layer = {"frame": 0, "arrow": 2, "line": 2}
        for element in sorted(args.elements, key=lambda item: layer.get(item.kind, 1)):
            spec = Spec(
                kind=element.kind,
                x=element.x,
                y=element.y,
                width=element.width,
                height=element.height,
                text=element.text,
                stroke=element.stroke,
                fill=element.fill,
                size=element.text_size,
                start=resolve(element.from_),
                end=resolve(element.to),
            )
            element_id = ids.get(element.ref) if element.ref else new_id()
            if element.kind in ("arrow", "line"):
                created.append((element, board.add_line(spec, element_id)))
            else:
                created.append((element, board.add(spec, element_id)))
        _frame(board, created, resolve)
        # In the order the agent gave them.
        made_for = {id(element): made for element, made in created}
        return [
            {
                "id": made_for[id(element)]["id"],
                "kind": element.kind,
                **({"ref": element.ref} if element.ref else {}),
            }
            for element in args.elements
        ]

    def report(whiteboard: Json, created: list[Json]) -> Outcome:
        lines = [
            f"- {item['id']} {item['kind']}" + (f" (ref {item['ref']})" if "ref" in item else "")
            for item in created
        ]
        return Outcome(
            {"whiteboard": whiteboard, "created": created},
            _lines(
                f"Added to the whiteboard {content.whiteboard_uri(args.whiteboard_id)} "
                f"(now version {whiteboard['version']}):",
                lines,
                "Nothing was added.",
            ),
        )

    def ids(created: list[Json]) -> Json:
        return {"created": [{"id": item["id"]} for item in created]}

    drawn = await _draw(call, args.whiteboard_id, change, ids)
    return report(drawn["whiteboard"], drawn["value"])


def _frame(board: Board, created: list[tuple[NewElement, Json]], resolve: Callable) -> None:
    """Put the new elements in their frames; a frame without a size is drawn around them."""
    members: dict[str, list[Json]] = {}
    for element, made in created:
        if element.frame is not None:
            members.setdefault(resolve(element.frame), []).append(made)
        if element.kind == "frame" and element.contains:
            contained = board.require(resolve(value) for value in element.contains)
            members.setdefault(made["id"], []).extend(contained)
    for frame_id, inside in members.items():
        [frame] = board.require([frame_id])
        if board.kind(frame) != "frame":
            raise ToolError(
                "whiteboard.invalid_frame", f"{frame_id} is not a frame", ids=[frame_id]
            )
        board.put_in_frame(frame, inside)
    for element, made in created:
        if element.kind != "frame" or (element.width and element.height):
            continue
        inside = board.children_of(made["id"])
        if inside:
            board.fit_frame(made, inside)
        elif element.x is None or element.y is None:
            raise ToolError(
                "request.invalid",
                "A frame needs x and y, or elements to hold (contains, or frame on them)",
            )


class ElementChange(Arguments):
    id: ElementId
    x: Coordinate | None = Field(default=None, description="Move it (shapes, texts, frames).")
    y: Coordinate | None = None
    width: Size | None = Field(default=None, description="Resize it (shapes, frames).")
    height: Size | None = None
    text: ElementText | None = Field(
        default=None,
        description="New words: a text's, a label (empty removes it), a frame's title.",
    )
    stroke: Stroke | None = None
    fill: Fill | None = None
    from_: Endpoint | None = Field(default=None, alias="from", description="Arrows and lines.")
    to: Endpoint | None = None


class UpdateElements(Arguments):
    whiteboard_id: Id
    changes: list[ElementChange] = Field(min_length=1, max_length=MAX_CHANGES)


def _change(board: Board, element: Json, change: ElementChange) -> None:
    kind = board.kind(element)
    asked = {
        "move": change.x is not None or change.y is not None,
        "resize": change.width is not None or change.height is not None,
        "connect": change.from_ is not None or change.to is not None,
    }
    can = {
        "move": kind not in ("arrow", "line"),
        "resize": kind not in ("arrow", "line", "text"),
        "connect": kind in ("arrow", "line"),
    }
    refused = [action for action, wanted in asked.items() if wanted and not can[action]]
    if refused:
        hint = " (point it with from and to)" if kind in ("arrow", "line") else ""
        raise ToolError(
            "whiteboard.invalid_change",
            f"A {kind} cannot {' or '.join(refused)}{hint}: {element['id']}",
            ids=[element["id"]],
        )
    if change.stroke is not None or change.fill is not None:
        board.set_colours(element, change.stroke, change.fill)
    if change.text is not None:
        board.set_text(element, change.text)
    if asked["resize"]:
        board.resize(element, change.width, change.height)
    if asked["move"]:
        board.move(element, change.x, change.y)
    if asked["connect"]:
        board.connect(element, _point(change.from_), _point(change.to))


@tool(
    "update_whiteboard_elements",
    UpdateElements,
    target="whiteboard",
    writes=True,
    description=(
        "Change elements of a whiteboard you can edit: move, resize, text, colours, where an "
        "arrow or line points; labels and attached arrows follow. Only the fields you give "
        "change. It needs no base_version and fails as a whole with "
        "whiteboard.element_not_found when one was deleted: read the board with "
        "get_whiteboard and retry. " + COLOURS_HELP
    ),
)
async def update_whiteboard_elements(call: Call, args: UpdateElements) -> Outcome:
    def change(board: Board) -> list[str]:
        board.require(item.id for item in args.changes)
        for item in args.changes:
            element = board.live(item.id)
            if element is None:
                raise ToolError(
                    "whiteboard.element_not_found",
                    f"Not on the whiteboard: {item.id}",
                    ids=[item.id],
                )
            _change(board, element, item)
        return list(dict.fromkeys(item.id for item in args.changes))

    drawn = await _draw(call, args.whiteboard_id, change)
    return Outcome(
        {"whiteboard": drawn["whiteboard"], "changed": drawn["value"]},
        f"Changed {len(drawn['value'])} element(s) of the whiteboard "
        f"{content.whiteboard_uri(args.whiteboard_id)} "
        f"(now version {drawn['whiteboard']['version']}).",
    )


class DeleteElements(Arguments):
    whiteboard_id: Id
    element_ids: list[ElementId] = Field(min_length=1, max_length=MAX_DELETIONS)


@tool(
    "delete_whiteboard_elements",
    DeleteElements,
    target="whiteboard",
    writes=True,
    description=(
        "Delete elements of a whiteboard you can edit, with their labels. Arrows attached to a "
        "deleted element stay where they are; what a deleted frame held stays on the board. "
        "It needs no base_version and fails as a whole with whiteboard.element_not_found when "
        "someone deleted one of them since: read the board again with get_whiteboard and retry."
    ),
)
async def delete_whiteboard_elements(call: Call, args: DeleteElements) -> Outcome:
    def change(board: Board) -> list[str]:
        for element in board.require(args.element_ids):
            if board.live(element["id"]) is not None:
                board.remove(element)
        return list(dict.fromkeys(args.element_ids))

    drawn = await _draw(call, args.whiteboard_id, change)
    return Outcome(
        {"whiteboard": drawn["whiteboard"], "deleted": drawn["value"]},
        f"Deleted {len(drawn['value'])} element(s) of the whiteboard "
        f"{content.whiteboard_uri(args.whiteboard_id)} "
        f"(now version {drawn['whiteboard']['version']}).",
    )


class DiagramNode(Arguments):
    id: str = Field(
        min_length=1, max_length=64, description="Your name for the node, used by the edges."
    )
    label: ElementText = Field(min_length=1)
    kind: Literal["rectangle", "ellipse", "diamond", "sticky"] = "rectangle"
    color: NodeColour | None = Field(
        default=None,
        description="Fills the node with the light shade and draws it with the strong one.",
    )


class DiagramEdge(Arguments):
    from_: str = Field(alias="from", min_length=1, max_length=64)
    to: str = Field(min_length=1, max_length=64)
    label: Annotated[str, StringConstraints(max_length=200)] | None = None


class AddDiagram(Arguments):
    whiteboard_id: Id
    nodes: list[DiagramNode] = Field(min_length=1, max_length=MAX_DIAGRAM_NODES)
    edges: list[DiagramEdge] = Field(default_factory=list, max_length=MAX_DIAGRAM_EDGES)
    direction: Literal["down", "right"] = Field(
        default="down", description="down: layers top to bottom. right: left to right."
    )
    at: PointArg | None = Field(default=None, description="Put its top-left corner here.")
    next_to: ElementId | None = Field(
        default=None, description="Put it to the right of this element."
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        keys = [node.id for node in self.nodes]
        if len(set(keys)) != len(keys):
            raise ValueError("node ids must be unique")
        for edge in self.edges:
            if edge.from_ not in keys or edge.to not in keys:
                raise ValueError(
                    f"the edge {edge.from_} -> {edge.to} names a node that is not given"
                )
            if edge.from_ == edge.to:
                raise ValueError(f"the edge {edge.from_} -> {edge.to} goes nowhere")
        if self.at is not None and self.next_to is not None:
            raise ValueError("give at or next_to, not both")
        return self


@tool(
    "add_whiteboard_diagram",
    AddDiagram,
    target="whiteboard",
    writes=True,
    replay={
        "whiteboard": {"id": "whiteboard"},
        # The element ids of the nodes in the order given, without the caller's names.
        "nodes": ["part"],
        "edges": [{"id": "part"}],
    },
    description=(
        "Draw a diagram on a whiteboard you can edit from nodes and edges: the server lays it "
        "out in layers (top-down or left-right), sizes the nodes to their labels and draws "
        "arrows that stay attached to them, in one change. By default it goes below everything "
        "already drawn; at puts it at a point, next_to to the right of an element. Returns the "
        "element id of every node and edge."
    ),
)
async def add_whiteboard_diagram(call: Call, args: AddDiagram) -> Outcome:
    nodes = [Node(node.id, node.label, node.kind) for node in args.nodes]
    placed = layout(nodes, [(edge.from_, edge.to) for edge in args.edges], args.direction)

    def change(board: Board) -> Json:
        if args.at is not None:
            origin = (args.at.x, args.at.y)
        elif args.next_to is not None:
            anchor = board.live(args.next_to)
            if anchor is None:
                raise ToolError(
                    "whiteboard.element_not_found",
                    f"Not on the whiteboard: {args.next_to}",
                    ids=[args.next_to],
                )
            origin = (
                float(anchor.get("x") or 0) + abs(float(anchor.get("width") or 0)) + 120,
                float(anchor.get("y") or 0),
            )
        else:
            bounds = board.bounds()
            origin = (bounds[0], bounds[3] + 120) if bounds else (0.0, 0.0)
        made: dict[str, str] = {}
        for node in args.nodes:
            x, y, width, height = placed[node.id]
            element = board.add(
                Spec(
                    kind=node.kind,
                    x=origin[0] + x,
                    y=origin[1] + y,
                    width=width,
                    height=height,
                    text=node.label,
                    stroke=node.color,
                    fill=node.color,
                ),
                new_id(),
            )
            made[node.id] = element["id"]
        edges = []
        for edge in args.edges:
            arrow = board.add_line(
                Spec(kind="arrow", start=made[edge.from_], end=made[edge.to], text=edge.label),
                new_id(),
            )
            edges.append({"id": arrow["id"], "from": edge.from_, "to": edge.to})
        return {"nodes": made, "edges": edges}

    def report(whiteboard: Json, value: Json) -> Outcome:
        lines = [f"- node {key}: {element_id}" for key, element_id in value["nodes"].items()]
        lines += [f"- edge {edge['from']} -> {edge['to']}: {edge['id']}" for edge in value["edges"]]
        return Outcome(
            {"whiteboard": whiteboard, **value},
            _lines(
                f"Drew the diagram on the whiteboard {content.whiteboard_uri(args.whiteboard_id)} "
                f"(now version {whiteboard['version']}):",
                lines,
                "Nothing was drawn.",
            ),
        )

    def ids(value: Json) -> Json:
        return {
            "nodes": list(value["nodes"].values()),
            "edges": [{"id": edge["id"]} for edge in value["edges"]],
        }

    drawn = await _draw(call, args.whiteboard_id, change, ids)
    return report(drawn["whiteboard"], drawn["value"])
