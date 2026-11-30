"""Compare revisions without exposing object identities or content in a receipt."""

import hmac
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated

from fastapi import Header, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import (
    BigInteger,
    Select,
    String,
    delete,
    func,
    literal,
    literal_column,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.crypto import DecryptionError, decrypt, encrypt
from syna.errors import ApiError
from syna.pages.models import UndoCheckpoint

MESSAGE = "This changed since; undo is no longer available"
LIFETIME = timedelta(minutes=10)
REPLAY_HEADER = "X-Undo-Replay"
ReplayIds = Annotated[str | None, Header(alias=REPLAY_HEADER, max_length=1849)]
type Sequences = dict[str, int | None]
type Transitions = dict[str, tuple[int | None, int | None]]


class PlacementAnchor(BaseModel):
    id: uuid.UUID
    position: float | None
    sequence: int | None


type PlacementAnchors = tuple[PlacementAnchor | None, PlacementAnchor | None]
type PlacementNeighbours = tuple[uuid.UUID | None, uuid.UUID | None]


def changed(code: str = "database.conflict") -> ApiError:
    return ApiError(409, code, MESSAGE)


def tree_sequence(model: type):
    return func.coalesce(model.tree_change_seq, model.change_seq)


def revisions(model: type, *conditions) -> Select:
    if hasattr(model, "tree_change_seq"):
        sequence = tree_sequence(model)
        written = literal_column(f"{model.__tablename__}.xmin = pg_current_xact_id()::xid")
    else:
        sequence = model.change_seq
        # The trigger stamps the transaction that changed the revision, even in a savepoint.
        written = model.change_xid == func.pg_current_xact_id().cast(String).cast(BigInteger)
    return select(
        literal(model.__tablename__).label("object_type"),
        model.id,
        sequence.label("sequence"),
        written.label("written"),
    ).where(*conditions)


def stamp(purpose: str, target: uuid.UUID, *sequences: int | None) -> str:
    """An equality token for an authorized object, without exposing sequence positions."""
    key = get_settings().secret_key.get_secret_value().encode()
    return hmac.digest(key, repr((purpose, target, sequences)).encode(), "sha256").hex()


@dataclass
class Snapshot:
    sequences: Sequences = field(default_factory=dict)
    written: set[str] = field(default_factory=set)

    def include(self, other: "Snapshot") -> None:
        self.sequences.update(other.sequences)
        self.written.update(other.written)


async def snapshot(session: AsyncSession, *objects: Select) -> Snapshot:
    """Read the exact set of objects and their sequences, including additions and removals.

    The caller holds the locks for the affected objects and has checked permission
    to perform the action. These queries read only internal revision metadata.
    """
    result = Snapshot()
    async for table, id_, sequence, written in await session.stream(union_all(*objects)):
        key = f"{table}:{id_}"
        result.sequences[key] = sequence
        if written:
            result.written.add(key)
    return result


def digest(state: Sequences, order: tuple[uuid.UUID, ...] | None = None) -> str:
    digest = sha256()
    for key in sorted(state):
        digest.update(f"{key}:{state[key]}\n".encode())
    if order is not None:
        digest.update(b"order:")
        for id_ in order:
            digest.update(id_.bytes)
    return digest.hexdigest()


class Receipt(BaseModel):
    actor: uuid.UUID
    action: str
    target: str
    state: str
    expires: datetime
    checkpoint: uuid.UUID | None = None
    visible_anchors: PlacementAnchors | None = None
    visible_neighbours: PlacementNeighbours | None = None

    @classmethod
    def read(
        cls,
        token: str,
        actor: uuid.UUID,
        action: str,
        target: str,
        *,
        keep_revision: bool = False,
        code: str = "database.conflict",
    ) -> "Receipt":
        try:
            receipt = cls.model_validate_json(decrypt(token))
        except (DecryptionError, ValidationError) as error:
            raise changed(code) from error
        if (receipt.actor, receipt.action, receipt.target) != (actor, action, target):
            raise changed(code)
        if not keep_revision and receipt.expires <= datetime.now(UTC):
            raise changed(code)
        return receipt

    @classmethod
    def issue(
        cls,
        replay: "Replay",
        action: str,
        target: str,
        state: Sequences,
        visible_anchors: PlacementAnchors | None,
        visible_neighbours: PlacementNeighbours | None,
    ) -> str:
        return encrypt(
            cls(
                actor=replay.actor,
                action=action,
                target=target,
                state=digest(state),
                expires=replay.expires,
                checkpoint=replay.id,
                visible_anchors=visible_anchors,
                visible_neighbours=visible_neighbours,
            ).model_dump_json(exclude_none=True)
        )


@dataclass
class Action:
    before: Snapshot
    carried: Sequences = field(default_factory=dict)
    receipt: Receipt | None = None


@dataclass
class Replay:
    session: AsyncSession
    actor: uuid.UUID
    ids: str | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4, init=False)
    expires: datetime = field(default_factory=lambda: datetime.now(UTC) + LIFETIME, init=False)
    previous: Transitions = field(default_factory=dict, init=False)
    replayed: Transitions = field(default_factory=dict, init=False)
    tokens: dict[str, str] = field(default_factory=dict, init=False)
    # Stored with the checkpoint for the action to read back on its undo.
    carried: dict[str, list[str]] | None = field(default=None, init=False)
    _checkpoints: dict[uuid.UUID, UndoCheckpoint] = field(default_factory=dict, init=False)
    _loaded: set[uuid.UUID] = field(default_factory=set, init=False)

    async def _load(self, ids: set[uuid.UUID]) -> None:
        ids = ids.difference(self._loaded)
        if ids:
            records = await self.session.scalars(
                select(UndoCheckpoint).where(
                    UndoCheckpoint.id.in_(ids),
                    UndoCheckpoint.actor_id == self.actor,
                    UndoCheckpoint.expires_at > func.now(),
                )
            )
            self._checkpoints.update((record.id, record) for record in records)
            self._loaded.update(ids)

    async def checkpoint(self, id_: uuid.UUID) -> UndoCheckpoint | None:
        """A checkpoint of the actor, when it has not expired."""
        await self._load({id_})
        return self._checkpoints.get(id_)

    async def check(
        self,
        state: Sequences,
        expected: str,
        checkpoint: uuid.UUID | None,
        *,
        order: tuple[uuid.UUID, ...] | None = None,
        code: str = "database.conflict",
        recorded_at: datetime | None = None,
    ) -> UndoCheckpoint | None:
        original = None
        if checkpoint is not None:
            await self._load({checkpoint})
            original = self._checkpoints.get(checkpoint)
            if original is None and recorded_at is None:
                raise changed(code)
        if digest(state, order) == expected:
            return original
        since = original.created_at if original is not None else recorded_at
        if since is not None and digest(await self._rebase(state, since, code), order) == expected:
            return original
        raise changed(code)

    async def _rebase(self, state: Sequences, since: datetime, code: str) -> Sequences:
        if not self.ids:
            return state
        try:
            ids = {uuid.UUID(id_) for id_ in self.ids.split(",")}
        except ValueError as error:
            raise changed(code) from error
        await self._load(ids)
        state = state.copy()
        # A write in between breaks the chain at that object. Older checkpoints
        # did not record both sequences and cannot establish continuity.
        patches = (self._checkpoints[id_] for id_ in ids if id_ in self._checkpoints)
        for patch in sorted(patches, key=lambda patch: patch.created_at, reverse=True):
            if patch.created_at > since:
                for key in state.keys() & patch.replayed.keys():
                    previous, current = patch.replayed[key]
                    if state[key] == current and isinstance(patch.previous.get(key), (list, tuple)):
                        state[key] = previous
        return state

    async def prepare(
        self,
        state: Snapshot,
        original: UndoCheckpoint | None,
        *,
        code: str = "database.conflict",
    ) -> Action:
        action = Action(state)
        if original is not None:
            rebased = await self._rebase(state.sequences, original.created_at, code)
            for key in state.sequences.keys() & original.previous.keys():
                transition = original.previous[key]
                if isinstance(transition, (list, tuple)):
                    previous, current = transition
                    if current in (state.sequences[key], rebased[key]):
                        action.carried[key] = previous
        return action

    async def start(
        self,
        state: Snapshot,
        action: str,
        target: str,
        token: str | None,
        *,
        keep_revision: bool = False,
        receipt_state: Sequences | None = None,
        placement_state: Sequences | None = None,
        code: str = "database.conflict",
    ) -> Action:
        """Starts an action; a refused receipt answers 409 with ``code``."""
        if token is None:
            return Action(state)
        receipt = Receipt.read(
            token, self.actor, action, target, keep_revision=keep_revision, code=code
        )
        if receipt.visible_neighbours is not None:
            receipt_state = placement_state
        original = await self.check(
            state.sequences if receipt_state is None else receipt_state,
            receipt.state,
            receipt.checkpoint,
            code=code,
            recorded_at=receipt.expires - LIFETIME if keep_revision else None,
        )
        prepared = await self.prepare(state, original)
        prepared.receipt = receipt
        return prepared

    def record(self, action: Action, after: Snapshot) -> None:
        for key in after.written & action.before.sequences.keys():
            previous = action.before.sequences[key]
            current = after.sequences[key]
            if previous != current:
                self.previous[key] = (previous, current)
                if key in action.carried:
                    self.replayed[key] = (action.carried[key], current)

    def finish(
        self,
        action: Action,
        state: Snapshot,
        inverse: str,
        target: str,
        *,
        key: str | None = None,
        visible_anchors: PlacementAnchors | None = None,
        visible_neighbours: PlacementNeighbours | None = None,
        receipt_state: Sequences | None = None,
    ) -> None:
        self.record(action, state)
        self.tokens[key or target] = Receipt.issue(
            self,
            inverse,
            target,
            state.sequences if receipt_state is None else receipt_state,
            visible_anchors,
            visible_neighbours,
        )

    async def save(self) -> None:
        # The checkpoint is committed atomically with the mutation.
        await self.session.execute(
            delete(UndoCheckpoint).where(
                UndoCheckpoint.actor_id == self.actor, UndoCheckpoint.expires_at <= func.now()
            )
        )
        # Use statement time, since this transaction may have waited for another replay.
        self.session.add(
            UndoCheckpoint(
                id=self.id,
                actor_id=self.actor,
                created_at=func.clock_timestamp(),
                expires_at=self.expires,
                previous=self.previous,
                replayed=self.replayed,
                carried=self.carried,
            )
        )


def response_headers(response: Response, target: str, replay: Replay) -> None:
    response.headers["X-Undo-Token"] = replay.tokens[target]
    if replay.replayed:
        response.headers[REPLAY_HEADER] = str(replay.id)
