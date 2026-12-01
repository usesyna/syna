"""Short-lived, account-bound receipts for reversing a tree move."""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, permissions
from syna.auth.principal import Principal
from syna.crypto import DecryptionError, decrypt, encrypt
from syna.errors import ApiError
from syna.files.models import MemoryFile
from syna.memory.models import MemoryItem
from syna.pages.models import Page
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard

type Node = Page | Whiteboard
type Kind = Literal["page", "whiteboard"]
# An absent physical anchor occupies the same space in the encrypted receipt.
NO_ANCHOR = uuid.UUID(int=0)


class Location(BaseModel):
    project_id: uuid.UUID
    parent_id: uuid.UUID | None
    before_id: uuid.UUID | None = None


class Receipt(BaseModel):
    purpose: Literal["tree-move-v3"]
    actor: uuid.UUID
    target: uuid.UUID
    kind: Kind
    origin: Location
    physical_before: uuid.UUID
    state: str
    expires_at: datetime
    checkpoint: uuid.UUID | None = None


def changed() -> ApiError:
    return change_history.changed("page.move_history_changed")


async def siblings(
    session: AsyncSession,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    *,
    principal: Principal | None = None,
) -> list[tuple[uuid.UUID, int, bool]]:
    pages = select(Page.id, Page.position, literal(True)).where(
        Page.project_id == project_id, Page.parent_id.is_not_distinct_from(parent_id)
    )
    scope = None
    if principal is not None:
        scope = permissions.access_scope_cte(principal, project_id=project_id)
        pages = pages.join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        ).where(Page.trashed_at.is_(None))
    items = pages
    if parent_id is not None:
        boards = select(Whiteboard.id, Whiteboard.position, literal(False)).where(
            Whiteboard.project_id == project_id, Whiteboard.parent_page_id == parent_id
        )
        if scope is not None:
            boards = boards.join(
                scope,
                permissions.content_visible(
                    principal, scope, Whiteboard.project_id, Whiteboard.level_rank
                ),
            ).where(Whiteboard.trashed_at.is_(None))
        items = pages.union_all(boards)
    result = (await session.execute(items)).all()
    return [
        (id_, position, page)
        for id_, position, page in sorted(result, key=lambda row: (row[1], row[0]))
    ]


def _parent(node: Node) -> uuid.UUID | None:
    return node.parent_id if isinstance(node, Page) else node.parent_page_id


def _location(node: Node) -> tuple[uuid.UUID, uuid.UUID | None]:
    return node.project_id, _parent(node)


def _destination(location: Location) -> tuple[uuid.UUID, uuid.UUID | None]:
    return location.project_id, location.parent_id


async def _state(
    session: AsyncSession,
    node: Node,
    origin: Location,
    principal: Principal,
    files: Collection[uuid.UUID] = (),
) -> tuple[change_history.Snapshot, tuple[uuid.UUID, ...] | None]:
    from syna.pages import branch_history

    if _location(node) == _destination(origin):
        order = (
            tuple(
                id_ for id_, _, _ in await siblings(session, *_location(node), principal=principal)
            )
            if isinstance(node, Page) or _parent(node) is not None
            else ()
        )
        return await change_history.snapshot(
            session, change_history.revisions(type(node), type(node).id == node.id)
        ), order
    parents = {id_ for id_ in (_parent(node), origin.parent_id) if id_ is not None}
    branch = (
        branch_history.subtree(node.id)
        if isinstance(node, Page)
        else branch_history.whiteboard_objects(
            select(Whiteboard.id).where(Whiteboard.id == node.id)
        )
    )
    return (
        await change_history.snapshot(
            session,
            *branch,
            change_history.revisions(Page, Page.id.in_(parents)),
            change_history.revisions(Attachment, Attachment.id.in_(list(files))),
        ),
        None,
    )


async def _sibling_sequences(
    session: AsyncSession, principal: Principal, *locations: Location
) -> change_history.Snapshot:
    pages, boards = set(), set()
    for project, parent in {_destination(location) for location in locations}:
        for id_, _, is_page in await siblings(session, project, parent, principal=principal):
            (pages if is_page else boards).add(id_)
    return await change_history.snapshot(
        session,
        change_history.revisions(Page, Page.id.in_(pages)),
        change_history.revisions(Whiteboard, Whiteboard.id.in_(boards)),
    )


class MoveHistory:
    def __init__(
        self,
        principal: Principal,
        target: uuid.UUID,
        kind: Kind,
        token: str | None,
        replay: change_history.Replay,
    ):
        self.principal = principal
        self.target = target
        self.kind = kind
        self.replay = replay
        self.receipt: Receipt | None = None
        if token is not None:
            try:
                self.receipt = Receipt.model_validate_json(decrypt(token))
            except (DecryptionError, ValidationError) as error:
                raise changed() from error
            if (self.receipt.actor, self.receipt.target, self.receipt.kind) != (
                principal.user_id,
                target,
                kind,
            ) or self.receipt.expires_at <= datetime.now(UTC):
                raise changed()
        self.origin: Location | None = None
        self.physical_before: uuid.UUID | None = None
        self.token: str | None = None
        self.replay_id: uuid.UUID | None = None
        self.files: list[uuid.UUID] = []
        self.items: list[uuid.UUID] = []
        # On an undo, the files and memory items that went along with the move it reverses,
        # kept with its checkpoint: the undo takes back only these.
        self.undo_files: list[uuid.UUID] | None = None
        self.undo_items: list[uuid.UUID] | None = None
        # The revisions of those files the receipt was checked against.
        self.undo_file_state: change_history.Sequences = {}

    async def carry(
        self, session: AsyncSession, files: list[uuid.UUID], items: list[uuid.UUID]
    ) -> None:
        """Remember what goes along with the move, for its undo, before it changes: the
        revisions of the files are what a later undo replays back to."""
        self.files, self.items = files, items
        if self.origin is not None and files:
            self.action.before.include(
                await change_history.snapshot(
                    session, change_history.revisions(Attachment, Attachment.id.in_(files))
                )
            )

    async def confirm_files(self, session: AsyncSession) -> None:
        """On an undo, read the files it takes back again once they are locked, their items
        first as their own changes lock them: a change that held a file while the receipt was
        checked, and committed since, refuses the undo before anything changes."""
        if self.receipt is None or not self.undo_files:
            return
        await session.execute(
            select(MemoryItem.id)
            .join(MemoryFile, MemoryFile.item_id == MemoryItem.id)
            .where(MemoryFile.attachment_id.in_(self.undo_files))
            .order_by(MemoryItem.id)
            .with_for_update(of=MemoryItem)
        )
        await session.execute(
            select(Attachment.id)
            .where(Attachment.id.in_(self.undo_files))
            .order_by(Attachment.id)
            .with_for_update()
        )
        now = await change_history.snapshot(
            session, change_history.revisions(Attachment, Attachment.id.in_(self.undo_files))
        )
        if now.sequences != self.undo_file_state:
            raise changed()

    async def check(
        self, session: AsyncSession, node: Node, destination: Location
    ) -> uuid.UUID | None:
        if isinstance(node, Page) and _location(node) != _destination(destination):
            from syna.pages import branch_history

            await branch_history.lock_schemas(session, [node.id])
        if self.receipt is not None:
            stored = (
                await self.replay.checkpoint(self.receipt.checkpoint)
                if self.receipt.checkpoint is not None
                else None
            )
            carried = (stored.carried if stored is not None else None) or {}
            self.undo_files = [uuid.UUID(id_) for id_ in carried.get("files", ())]
            self.undo_items = [uuid.UUID(id_) for id_ in carried.get("items", ())]
        state, order = await _state(
            session, node, destination, self.principal, self.undo_files or ()
        )
        files = {f"{Attachment.__tablename__}:{id_}" for id_ in self.undo_files or ()}
        self.undo_file_state = {
            key: sequence for key, sequence in state.sequences.items() if key in files
        }
        original = None
        before_id = destination.before_id
        if self.receipt is not None:
            if self.receipt.expires_at <= datetime.now(UTC):
                raise changed()
            original = await self.replay.check(
                state.sequences,
                self.receipt.state,
                self.receipt.checkpoint,
                order=order,
                code="page.move_history_changed",
            )
            location = (destination.project_id, destination.parent_id)
            if before_id is not None or self.receipt.physical_before != NO_ANCHOR:
                visible = [
                    id_
                    for id_, _, _ in await siblings(session, *location, principal=self.principal)
                    if id_ != node.id
                ]
                if before_id is not None and before_id not in visible:
                    raise changed()
                if self.receipt.physical_before not in (before_id, NO_ANCHOR):
                    physical = [id_ for id_, _, _ in await siblings(session, *location)]
                    end = visible.index(before_id) if before_id else len(visible)
                    start = physical.index(visible[end - 1]) + 1 if end else 0
                    stop = physical.index(before_id) if before_id else len(physical)
                    if self.receipt.physical_before in physical[start:stop]:
                        before_id = self.receipt.physical_before
        parent_id = _parent(node)
        next_visible = None
        if isinstance(node, Page) or parent_id is not None:
            location = (node.project_id, parent_id)
            physical = [id_ for id_, _, _ in await siblings(session, *location)]
            visible = [
                id_ for id_, _, _ in await siblings(session, *location, principal=self.principal)
            ]
            self.physical_before = next(iter(physical[physical.index(node.id) + 1 :]), None)
            next_visible = next(iter(visible[visible.index(node.id) + 1 :]), None)
        self.origin = Location(
            project_id=node.project_id,
            parent_id=parent_id,
            before_id=next_visible,
        )
        if destination == self.origin and self.receipt is None:
            self.origin = None
        else:
            state.include(
                await _sibling_sequences(session, self.principal, self.origin, destination)
            )
            self.action = await self.replay.prepare(
                state, original, code="page.move_history_changed"
            )
            self.destination = destination
        return before_id

    async def finish(self, session: AsyncSession, node: Node) -> None:
        if self.origin is None:
            return
        await session.flush()
        state, order = await _state(session, node, self.origin, self.principal, self.files)
        self.token = encrypt(
            Receipt(
                purpose="tree-move-v3",
                actor=self.principal.user_id,
                target=self.target,
                kind=self.kind,
                origin=self.origin,
                physical_before=self.physical_before or NO_ANCHOR,
                state=change_history.digest(state.sequences, order),
                expires_at=self.replay.expires,
                checkpoint=self.replay.id,
            ).model_dump_json()
        )
        if self.files or self.items:
            self.replay.carried = {
                "files": [str(id_) for id_ in self.files],
                "items": [str(id_) for id_ in self.items],
            }
        state.include(
            await _sibling_sequences(session, self.principal, self.origin, self.destination)
        )
        self.replay.record(self.action, state)
        await self.replay.save()
        if self.replay.replayed:
            self.replay_id = self.replay.id
