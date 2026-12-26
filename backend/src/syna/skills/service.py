"""Skills: drafts, versions, review and approval, suspension, trash, duplicates and usage.

Functions add and flush; the caller commits. Who reads or changes a skill is
decided by ``syna.permissions``: every query that returns skills joins the access
scope of the caller through :func:`visible_skills`, so a skill out of reach is
answered exactly like one that does not exist.

Review: a version is approved only by an admin of the project, its authors included
(``SkillVersion.author_ids``: whoever changed the draft since the last proposal, and
the proposer), at a browser, for the exact content hash shown. Marking the files as
seen only helps who reads them one by one. Removing is immediate (suspend,
trash); adding back always goes through an approval (a rollback is a new
version).
"""

import secrets
import uuid
from collections import Counter
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    case,
    cast,
    delete,
    func,
    literal,
    select,
    true,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, defer, undefer

from syna import events, permissions
from syna.audit import router as audit
from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.errors import ApiError, raise_on_unique
from syna.extensions import registry
from syna.pages.models import PurgedTarget
from syna.pages.service import TRASH_RETENTION
from syna.permissions import Principal, ProjectAccess
from syna.skills import content, importing
from syna.skills.content import ContentError, Snapshot
from syna.skills.models import (
    Skill,
    SkillClient,
    SkillDraftFile,
    SkillDraftRevision,
    SkillReviewComment,
    SkillReviewMark,
    SkillRevision,
    SkillUsage,
    SkillVersion,
    SkillVersionFile,
    SkillVersionState,
)
from syna.skills.schemas import (
    SkillActivity,
    SkillCommentOut,
    SkillCreate,
    SkillDiff,
    SkillDraftRevisionOut,
    SkillDraftRevisionSummary,
    SkillDraftUpdate,
    SkillFileChange,
    SkillFileIn,
    SkillFileOut,
    SkillHint,
    SkillIssue,
    SkillOut,
    SkillPerson,
    SkillReview,
    SkillReviewFile,
    SkillSummary,
    SkillTrashed,
    SkillUsageEntry,
    SkillUsageOut,
    SkillVersionOut,
    SkillVersionSummary,
)
from syna.workspaces import hold
from syna.workspaces import people as known_people
from syna.workspaces.models import ConfidentialityLevel, Project, Role
from syna.workspaces.schemas import AudienceGain, ContentMoveChange
from syna.workspaces.service import ensure_level_exists, ensure_widening_confirmed, move_change

OPEN_STATES = (SkillVersionState.IN_REVIEW, SkillVersionState.CHANGES_REQUESTED)


@dataclass(frozen=True, slots=True)
class SkillAccess:
    """A skill the caller can read, with the caller's role and clearance in its project."""

    skill: Skill
    access: ProjectAccess
    principal: Principal


def _not_found() -> ApiError:
    return ApiError(404, "skill.not_found", "Skill not found")


def _version_not_found() -> ApiError:
    return ApiError(404, "skill.version_not_found", "Version not found")


def _conflict(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(409, code, detail, params=params)


def _slug_taken() -> ApiError:
    return _conflict("skill.slug_taken", "Another skill of the project has this agent name")


@contextmanager
def _content_rules() -> Iterator[None]:
    try:
        yield
    except ContentError as error:
        raise ApiError(error.status, error.code, error.detail, params=error.params) from error


def _now() -> datetime:
    return datetime.now(UTC)


# --- Reading ----------------------------------------------------------------


def visible_skills(principal: Principal, *, project_id: uuid.UUID | None = None) -> Select:
    """``SELECT Skill, role, clearance_rank`` for the skills the caller can read.

    Trashed skills are included: filter on ``Skill.trashed_at``.
    """
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    return select(Skill, scope.c.role, scope.c.clearance_rank).join_from(
        Skill,
        scope,
        permissions.content_visible(principal, scope, Skill.project_id, Skill.level_rank),
    )


def _found(principal: Principal, row) -> SkillAccess:
    skill: Skill = row.Skill
    access = ProjectAccess(
        principal.user_id, skill.workspace_id, skill.project_id, row.role, row.clearance_rank
    )
    return SkillAccess(skill, access, principal)


async def find_skill(
    session: AsyncSession, principal: Principal, skill_id: uuid.UUID
) -> SkillAccess | None:
    stmt = (
        visible_skills(principal)
        .where(Skill.id == skill_id)
        .execution_options(populate_existing=True)
    )
    row = (await session.execute(stmt)).one_or_none()
    return None if row is None else _found(principal, row)


def _check_trash(skill: Skill, in_trash: bool | None) -> None:
    if in_trash is False and skill.trashed_at is not None:
        raise _conflict("skill.trashed", "This skill is in the trash")
    if in_trash is True and skill.trashed_at is None:
        raise _conflict("skill.not_trashed", "This skill is not in the trash")


async def _lock_projects(
    session: AsyncSession, project_ids: Collection[uuid.UUID], *, write: bool = False
) -> set[uuid.UUID]:
    """Hold active projects, in one order, before anything in them: a merge, a move, a change
    of their level or trash locks the project first too, and waits (or is waited for).
    ``write`` also orders the writers that count skills or take agent names among
    themselves. Returns the projects held."""
    held = await session.scalars(
        select(Project.id)
        .where(Project.id.in_(sorted(set(project_ids))), permissions.active_project(Project.id))
        .order_by(Project.id)
        .with_for_update(read=not write, key_share=write)
    )
    return set(held)


async def _relock(
    session: AsyncSession,
    principal: Principal,
    skill_id: uuid.UUID,
    minimum: Role,
    *,
    in_trash: bool | None,
    projects: Collection[uuid.UUID] = (),
    write_project: bool = False,
    missing=_not_found,
) -> SkillAccess:
    """Before a change: hold the project of the skill (and ``projects``), the skill, then the
    caller's membership, and check access again as it is now. A check made before waiting
    can be out of date: a move, a raised level or a lower role may have committed since."""
    found = await find_skill(session, principal, skill_id)
    if found is None:
        raise missing()
    project_id = found.skill.project_id
    await _lock_projects(session, {project_id, *projects}, write=write_project)
    skill = await session.scalar(
        select(Skill)
        .where(Skill.id == skill_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if skill is None:
        raise missing()
    if skill.project_id != project_id:
        # Moved where the caller may no longer read it: that is not told.
        if await find_skill(session, principal, skill_id) is None:
            raise missing()
        raise _conflict("skill.moved", "The skill was moved in the meantime: try again")
    await permissions.lock_membership(session, principal, skill.workspace_id)
    found = await find_skill(session, principal, skill_id)
    if found is None:
        raise missing()
    permissions.ensure_role(found.access, minimum)
    _check_trash(found.skill, in_trash)
    return found


async def get_skill(
    session: AsyncSession,
    principal: Principal,
    skill_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
    *,
    in_trash: bool | None = None,
    lock: bool = False,
) -> SkillAccess:
    """The skill, or 404 ``skill.not_found`` when the caller cannot read it. ``lock`` holds
    it for a change, with access checked again under the locks (:func:`_relock`)."""
    if lock:
        return await _relock(session, principal, skill_id, minimum, in_trash=in_trash)
    found = await find_skill(session, principal, skill_id)
    if found is None:
        raise _not_found()
    permissions.ensure_role(found.access, minimum)
    _check_trash(found.skill, in_trash)
    return found


async def _hold(session: AsyncSession, found: SkillAccess) -> SkillAccess:
    """Before reading what a skill holds (versions, files, usage): share-lock it, so that it
    neither moves nor changes until the transaction ends, and check access again as it is
    now. What was checked before may be out of date: the skill may have moved to a project
    the caller does not read, and been written there since."""
    await session.execute(
        select(Skill.id).where(Skill.id == found.skill.id).with_for_update(read=True)
    )
    fresh = await find_skill(session, found.principal, found.skill.id)
    if fresh is None:
        raise _not_found()
    return fresh


async def get_version(
    session: AsyncSession,
    principal: Principal,
    version_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
    *,
    lock: bool = False,
) -> tuple[SkillAccess, SkillVersion]:
    """A version and its skill; 404 ``skill.version_not_found`` when the caller cannot read it.

    Changing a version needs its skill out of the trash.
    """
    skill_id = await session.scalar(
        select(SkillVersion.skill_id).where(SkillVersion.id == version_id)
    )
    if skill_id is None:
        raise _version_not_found()
    in_trash = None if minimum is Role.VIEWER else False
    if lock:
        found = await _relock(
            session, principal, skill_id, minimum, in_trash=in_trash, missing=_version_not_found
        )
    else:
        found = await find_skill(session, principal, skill_id)
        if found is None:
            raise _version_not_found()
        permissions.ensure_role(found.access, minimum)
        _check_trash(found.skill, in_trash)
    stmt = select(SkillVersion).where(SkillVersion.id == version_id)
    if lock:
        stmt = stmt.with_for_update()
    version = await session.scalar(stmt.execution_options(populate_existing=True))
    if version is None:
        raise _version_not_found()
    return found, version


async def _draft_files(session: AsyncSession, skill_id: uuid.UUID) -> list[SkillDraftFile]:
    return list(
        await session.scalars(
            select(SkillDraftFile)
            .where(SkillDraftFile.skill_id == skill_id)
            .order_by(SkillDraftFile.path)
        )
    )


async def _version_files(
    session: AsyncSession, version_id: uuid.UUID, revision: int
) -> dict[str, str]:
    rows = await session.execute(
        select(
            SkillVersionFile.path, SkillVersionFile.stored_content, SkillVersionFile.encoding
        ).where(SkillVersionFile.version_id == version_id, SkillVersionFile.revision == revision)
    )
    return dict(
        sorted((path, content.loaded(path, value, encoding)) for path, value, encoding in rows)
    )


async def draft_snapshot(session: AsyncSession, skill: Skill) -> Snapshot:
    files = await _draft_files(session, skill.id)
    return Snapshot(
        skill.slug,
        skill.name,
        skill.description,
        skill.body,
        {row.path: row.content for row in files},
    )


async def version_snapshot(session: AsyncSession, version: SkillVersion) -> Snapshot:
    """The content of the current revision of a version."""
    return Snapshot(
        version.slug,
        version.name,
        version.description,
        version.body,
        await _version_files(session, version.id, version.revision),
    )


async def _kept_revision(
    session: AsyncSession, version: SkillVersion, revision: int
) -> SkillRevision | None:
    return await session.scalar(
        select(SkillRevision).where(
            SkillRevision.version_id == version.id, SkillRevision.revision == revision
        )
    )


async def _revision_snapshot(
    session: AsyncSession, version: SkillVersion, kept: SkillRevision
) -> Snapshot:
    return Snapshot(
        kept.slug,
        kept.name,
        kept.description,
        kept.body,
        await _version_files(session, version.id, kept.revision),
    )


async def _versions(session: AsyncSession, skill_id: uuid.UUID) -> list[SkillVersion]:
    """Every version of a skill, newest first."""
    return list(
        await session.scalars(
            select(SkillVersion)
            .where(SkillVersion.skill_id == skill_id)
            .order_by(SkillVersion.number.desc())
            .execution_options(populate_existing=True)
        )
    )


def _latest_approved(versions: list[SkillVersion]) -> SkillVersion | None:
    return next((v for v in versions if v.state is SkillVersionState.APPROVED), None)


def _open(versions: list[SkillVersion]) -> SkillVersion | None:
    return next((v for v in versions if v.state in OPEN_STATES), None)


@dataclass(frozen=True, slots=True)
class ServedFile:
    path: str
    sha256: str
    size: int


async def _stored_files(
    session: AsyncSession, versions: Collection[SkillVersion]
) -> dict[uuid.UUID, list[ServedFile]]:
    """The files of the current revision of each version, by path, with the digest and size
    the database computes from what it stores: the content is not loaded, and a stored
    digest is never taken for it."""
    files: dict[uuid.UUID, list[ServedFile]] = {version.id: [] for version in versions}
    if not files:
        return files
    # The bytes a digest covers: an image decoded from its base64.
    raw = case(
        (
            SkillVersionFile.encoding == "base64",
            func.decode(SkillVersionFile.stored_content, "base64"),
        ),
        else_=func.convert_to(SkillVersionFile.stored_content, "UTF8"),
    )
    rows = await session.execute(
        select(
            SkillVersionFile.version_id,
            SkillVersionFile.path,
            func.encode(func.sha256(raw), "hex"),
            func.octet_length(raw),
        )
        .join(SkillVersion, SkillVersion.id == SkillVersionFile.version_id)
        .where(
            SkillVersionFile.version_id.in_(files),
            SkillVersionFile.revision == SkillVersion.revision,
        )
        .order_by(SkillVersionFile.path)
    )
    for version_id, path, sha, size in rows:
        files[version_id].append(ServedFile(path, sha, size))
    return files


def _has_approved_content(version: SkillVersion, files: list[ServedFile]) -> bool:
    """Whether the stored content of a version, its files as computed by
    :func:`_stored_files`, still has the hash that was approved: the one rule for what is
    listed and what is read."""
    return version.approved_hash is not None and (
        content.digest_hash(
            version.slug,
            version.name,
            version.description,
            version.body,
            {file.path: file.sha256 for file in files},
        )
        == version.approved_hash
    )


async def _intact(session: AsyncSession, versions: Collection[SkillVersion]) -> set[uuid.UUID]:
    """The approved versions whose stored content still has the hash that was approved."""
    approved = [v for v in versions if v.approved_hash is not None]
    files = await _stored_files(session, approved)
    return {v.id for v in approved if _has_approved_content(v, files[v.id])}


def _candidate(skill: Skill, versions: list[SkillVersion]) -> SkillVersion | None:
    latest = _latest_approved(versions)
    if (
        latest is None
        or skill.trashed_at is not None
        or latest.suspended_at is not None
        or latest.approved_by_id is None
        or latest.approved_project_id != skill.project_id
        or latest.approved_hash != latest.content_hash
    ):
        return None
    return latest


async def _published(
    session: AsyncSession, skill: Skill, versions: list[SkillVersion]
) -> SkillVersion | None:
    """What clients receive: the last approved version, unless it is suspended, the skill is
    in the trash, who approved it is no longer recorded, or its stored content no longer has
    the hash that was approved."""
    candidate = _candidate(skill, versions)
    if candidate is None or candidate.id not in await _intact(session, [candidate]):
        return None
    return candidate


async def published_version(
    session: AsyncSession, found: SkillAccess
) -> tuple[SkillVersion, Snapshot] | None:
    """The published version of the skill with its content, for the clients, read with the
    skill held and access checked again (:func:`_hold`)."""
    found = await _hold(session, found)
    published = await _published(session, found.skill, await _versions(session, found.skill.id))
    if published is None:
        return None
    snapshot = await version_snapshot(session, published)
    if content.content_hash(snapshot) != published.approved_hash:
        return None
    return published, snapshot


@dataclass(frozen=True, slots=True)
class Served:
    """A published skill as agents receive it: its version and the digest and size of every
    file, ``SKILL.md`` first, as approved."""

    found: SkillAccess
    version: SkillVersion
    files: tuple[ServedFile, ...]


def _latest_approved_row():
    """The last approved version of each ``Skill`` row, as a lateral subquery."""
    return (
        select(SkillVersion)
        .where(SkillVersion.skill_id == Skill.id, SkillVersion.state == SkillVersionState.APPROVED)
        .order_by(SkillVersion.number.desc())
        .limit(1)
        .lateral("latest")
    )


def _published_rows(
    principal: Principal, *, project_id: uuid.UUID | None = None
) -> tuple[Select, Any]:
    """``SELECT Skill, role, clearance_rank, latest`` for the skills the caller reads whose
    last approved version (``latest``) is published as far as its row tells: the skill not
    in the trash, the version not suspended, with the content that was approved in its
    current project and who approved it recorded, under the agent name of the skill. Whether
    its stored files still have that content is checked apart (:func:`_has_approved_content`)."""
    latest_rows = _latest_approved_row()
    latest = aliased(SkillVersion, latest_rows)
    stmt = (
        visible_skills(principal, project_id=project_id)
        .add_columns(latest)
        .join(latest_rows, true())
        .where(
            Skill.trashed_at.is_(None),
            latest.suspended_at.is_(None),
            latest.approved_by_id.is_not(None),
            latest.approved_project_id == Skill.project_id,
            latest.approved_hash == latest.content_hash,
            latest.slug == Skill.slug,
        )
    )
    return stmt, latest


async def served_skills(
    session: AsyncSession,
    principal: Principal,
    *,
    project_id: uuid.UUID | None = None,
    slug: str | None = None,
    after: tuple[str, uuid.UUID] | None = None,
    through: tuple[str, uuid.UUID] | None = None,
    limit: int | None = None,
) -> list[Served]:
    """The published skills the caller reads, by agent name then project, without their
    content; ``project_id`` and ``slug`` narrow them, ``after`` starts past an (agent name,
    project), ``through`` ends at one (:func:`catalog_end`) and ``limit`` stops at that many.
    The digest and size of every file are computed by the database from what it stores, and
    a version whose files no longer have the approved hash (or hold a path a skill never
    has) is left out. With ``limit`` skills are read in batches of that many, until enough
    are served or none are left: only a skill left out for its files takes another batch,
    as the rest is filtered by the query."""
    stmt, _ = _published_rows(principal, project_id=project_id)
    stmt = stmt.order_by(Skill.slug, Skill.project_id).execution_options(populate_existing=True)
    if slug is not None:
        stmt = stmt.where(Skill.slug == slug)
    if through is not None:
        stmt = stmt.where(tuple_(Skill.slug, Skill.project_id) <= tuple_(*through))
    if limit is not None:
        stmt = stmt.limit(limit)
    kept: list[tuple[SkillAccess, SkillVersion, list[ServedFile]]] = []
    while True:
        batch = stmt
        if after is not None:
            batch = batch.where(tuple_(Skill.slug, Skill.project_id) > tuple_(*after))
        rows = list(await session.execute(batch))
        found = [(_found(principal, row), row[3]) for row in rows]
        files = await _stored_files(session, [version for _, version in found])
        for item, version in found:
            stored = files[version.id]
            if limit is not None and len(kept) == limit:
                break
            if not any(
                file.path.lower() in content.RESERVED_PATHS for file in stored
            ) and _has_approved_content(version, stored):
                kept.append((item, version, stored))
        if limit is None or len(kept) == limit or len(rows) < limit:
            break
        after = (rows[-1].Skill.slug, rows[-1].Skill.project_id)
    served = []
    for item, version, stored in kept:
        skill_md = content.render_skill_md(version.slug, version.description, version.body)
        first = ServedFile(content.SKILL_FILE, content.sha256(skill_md), content.size_of(skill_md))
        served.append(Served(item, version, (first, *stored)))
    return served


def catalog_end(principal: Principal, size: int) -> Select:
    """``SELECT slug, project_id`` of the ``size``-th skill the caller reads published as far
    as its row tells, by agent name then project. No row when they read fewer: then every
    one is served, known without reading any file. Otherwise where what a client may take
    ends is found among the skills served (:func:`served_skills`), as a skill whose stored
    files lost the approved content takes no place."""
    stmt, _ = _published_rows(principal)
    return (
        stmt.with_only_columns(Skill.slug, Skill.project_id)
        .order_by(Skill.slug, Skill.project_id)
        .offset(size - 1)
        .limit(1)
    )


def catalog_places(principal: Principal, through: tuple[str, uuid.UUID] | None) -> Select:
    """``SELECT id, version id, revision`` of the skills the caller reads published as far
    as their rows tell, up to the (agent name, project) ``through`` or all: what the end of
    what a client takes was found from. A skill that takes or leaves a place before it, or
    whose served version changes, reads otherwise."""
    stmt, latest = _published_rows(principal)
    stmt = stmt.with_only_columns(Skill.id, latest.id, latest.revision)
    if through is not None:
        stmt = stmt.where(tuple_(Skill.slug, Skill.project_id) <= tuple_(*through))
    return stmt


def publication(
    principal: Principal, served: Collection[Served]
) -> tuple[Select, list[tuple[Any, ...]]]:
    """A statement that reads how the skills ``served`` are published to the caller now, and
    the rows it reads while each is published as it was served: its version, the revision
    of its content and the hash approved. A version suspended, replaced by another approval
    or changed since, or a skill the caller no longer reads (its project, its level or a
    policy), reads otherwise."""
    stmt, latest = _published_rows(principal)
    stmt = stmt.with_only_columns(Skill.id, latest.id, latest.revision, latest.approved_hash).where(
        Skill.id.in_([item.found.skill.id for item in served])
    )
    rows = [
        (item.found.skill.id, item.version.id, item.version.revision, item.version.approved_hash)
        for item in served
    ]
    return stmt, rows


async def _people(
    session: AsyncSession, principal: Principal, user_ids: Collection[uuid.UUID | None]
) -> dict[uuid.UUID, str | None]:
    return dict(await known_people.names(session, principal, user_ids))


def _person(people: dict[uuid.UUID, str | None], user_id: uuid.UUID | None) -> SkillPerson | None:
    if user_id is None:
        return None
    return SkillPerson(user_id=user_id, name=people.get(user_id))


def _version_people(version: SkillVersion) -> list[uuid.UUID | None]:
    return [
        version.proposed_by_id,
        version.reviewer_id,
        version.decided_by_id,
        version.suspended_by_id,
    ]


def _summary(
    version: SkillVersion,
    numbers: dict[uuid.UUID, int],
    people: dict[uuid.UUID, str | None],
    published_id: uuid.UUID | None,
) -> SkillVersionSummary:
    return SkillVersionSummary(
        id=version.id,
        number=version.number,
        revision=version.revision,
        state=version.state,
        content_hash=version.content_hash,
        note=version.note,
        rollback_of_number=numbers.get(version.rollback_of_id) if version.rollback_of_id else None,
        base_number=numbers.get(version.base_version_id) if version.base_version_id else None,
        proposed_by=_person(people, version.proposed_by_id),
        proposed_at=version.proposed_at,
        reviewer=_person(people, version.reviewer_id),
        decided_by=_person(people, version.decided_by_id),
        decided_at=version.decided_at,
        decision_note=version.decision_note,
        approved_hash=version.approved_hash,
        suspended_at=version.suspended_at,
        suspended_by=_person(people, version.suspended_by_id),
        published=version.id == published_id,
    )


def _hints(change: content.FileChange, new: str | None) -> list[SkillHint]:
    if not change.script or new is None:
        return []
    return [
        SkillHint(kind=hint.kind, line=hint.line, match=hint.match)  # type: ignore[arg-type]
        for hint in content.touches(change.path, new)
    ]


def _file_changes(old: dict[str, str], new: dict[str, str]) -> list[SkillFileChange]:
    return [
        SkillFileChange(
            path=change.path,
            status=change.status,  # type: ignore[arg-type]
            sha256=change.sha256,
            old_sha256=change.old_sha256,
            script=change.script,
            added=change.added,
            removed=change.removed,
            diff=change.diff,
            binary=change.binary,
            mime_type=change.mime_type,
            size=change.size,
            old_size=change.old_size,
            image=change.image,
            old_image=change.old_image,
            hints=_hints(change, new.get(change.path)),
        )
        for change in content.compare(old, new)
    ]


def _files_out(files: dict[str, str]) -> list[SkillFileOut]:
    return [
        SkillFileOut(
            path=path,
            content=content.to_api(text),
            sha256=content.sha256(text),
            size=content.size_of(text),
            script=content.is_script(path, text),
            binary=content.is_binary(text),
            mime_type=content.mime_type(path, text),
        )
        for path, text in sorted(files.items())
    ]


def _summary_fields(
    found: SkillAccess,
    versions: list[SkillVersion],
    people: dict[uuid.UUID, str | None],
    published: SkillVersion | None,
    numbers: dict[uuid.UUID, int] | None = None,
) -> dict:
    """``versions`` holds at least the last approved version and the open proposal, newest
    first; ``numbers`` those of the versions the proposal names, when not among them."""
    skill = found.skill
    numbers = {**(numbers or {}), **{version.id: version.number for version in versions}}
    latest = _latest_approved(versions)
    proposal = _open(versions)
    reference = proposal or latest
    return {
        "id": skill.id,
        "workspace_id": skill.workspace_id,
        "project_id": skill.project_id,
        "level_rank": skill.level_rank,
        "slug": skill.slug,
        "name": skill.name,
        "description": skill.description,
        "published_number": published.number if published else None,
        "published_at": published.decided_at if published else None,
        "suspended": latest is not None and latest.suspended_at is not None,
        "open_proposal": (
            _summary(proposal, numbers, people, published.id if published else None)
            if proposal
            else None
        ),
        "has_unproposed_changes": reference is None or skill.draft_hash != reference.content_hash,
        "updated_at": skill.updated_at,
        "trashed_at": skill.trashed_at,
        "role": found.access.role,
    }


async def skill_out(session: AsyncSession, found: SkillAccess) -> SkillOut:
    found = await _hold(session, found)
    skill = found.skill
    versions = await _versions(session, skill.id)
    proposal = _open(versions)
    people = await _people(session, found.principal, _version_people(proposal) if proposal else [])
    snapshot = await draft_snapshot(session, skill)
    latest = _latest_approved(versions)
    old = content.all_files(await version_snapshot(session, latest)) if latest else {}
    # Where it was copied from, only for whoever can read that skill.
    source = (
        await find_skill(session, found.principal, skill.duplicated_from_id)
        if skill.duplicated_from_id is not None
        else None
    )
    published = await _published(session, skill, versions)
    return SkillOut(
        **_summary_fields(found, versions, people, published),
        draft_revision=skill.draft_revision,
        draft_hash=skill.draft_hash,
        body=skill.body,
        skill_md=content.render_skill_md(skill.slug, skill.description, skill.body),
        files=_files_out(dict(snapshot.files)),
        issues=[
            SkillIssue(code=issue.code, severity=issue.severity, path=issue.path)  # type: ignore[arg-type]
            for issue in content.validate(snapshot)
        ],
        file_changes=_file_changes(old, content.all_files(snapshot)),
        created_by_id=skill.created_by_id,
        created_at=skill.created_at,
        duplicated_from_id=source.skill.id if source is not None else None,
    )


async def list_skills(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID, query: str | None = None
) -> list[SkillSummary]:
    """The skills of a project the caller can read, by name; ``query`` searches the name,
    the description and the instructions of the draft."""
    stmt = (
        visible_skills(principal, project_id=project_id)
        .where(Skill.trashed_at.is_(None))
        .order_by(func.lower(Skill.name), Skill.id)
    )
    if query and query.strip():
        pattern = (
            "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        )
        stmt = stmt.where(
            Skill.name.ilike(pattern) | Skill.description.ilike(pattern) | Skill.body.ilike(pattern)
        )
    # Only what a summary shows, read in the same statement as the skills, so from one
    # snapshot of the database where the caller reads them: the last approved version of
    # each skill, whose content is checked against its approval, and the open proposal,
    # without its content. Every other version stays unread, however long the history.
    latest_rows = (
        select(SkillVersion)
        .where(SkillVersion.skill_id == Skill.id, SkillVersion.state == SkillVersionState.APPROVED)
        .order_by(SkillVersion.number.desc())
        .limit(1)
        .lateral("latest")
    )
    proposal_rows = (
        select(SkillVersion)
        .where(SkillVersion.skill_id == Skill.id, SkillVersion.state.in_(OPEN_STATES))
        .limit(1)
        .lateral("proposal")
    )
    latest = aliased(SkillVersion, latest_rows)
    proposal = aliased(SkillVersion, proposal_rows)
    stmt = (
        stmt.add_columns(latest, proposal)
        .outerjoin(latest_rows, true())
        .outerjoin(proposal_rows, true())
        .options(defer(proposal.description), defer(proposal.body))
        .execution_options(populate_existing=True)
    )
    found: list[SkillAccess] = []
    versions: dict[uuid.UUID, list[SkillVersion]] = {}
    for row in await session.execute(stmt):
        item = _found(principal, row)
        found.append(item)
        versions[item.skill.id] = sorted(
            (version for version in row[3:] if version is not None),
            key=lambda version: version.number,
            reverse=True,
        )
    if not found:
        return []
    named = {
        version_id
        for item in versions.values()
        for version in item
        if version.state in OPEN_STATES
        for version_id in (version.base_version_id, version.rollback_of_id)
        if version_id is not None
    }
    numbers = dict(
        (
            await session.execute(
                select(SkillVersion.id, SkillVersion.number).where(SkillVersion.id.in_(named))
            )
        ).all()
        if named
        else []
    )
    people = await _people(
        session,
        principal,
        [
            user
            for item in versions.values()
            for version in item
            if version.state in OPEN_STATES
            for user in _version_people(version)
        ],
    )
    candidates = {
        item.skill.id: candidate
        for item in found
        if (candidate := _candidate(item.skill, versions[item.skill.id])) is not None
    }
    intact = await _intact(session, candidates.values())
    return [
        SkillSummary(
            **_summary_fields(
                item,
                versions[item.skill.id],
                people,
                published
                if (published := candidates.get(item.skill.id)) and published.id in intact
                else None,
                numbers,
            )
        )
        for item in found
    ]


async def list_versions(session: AsyncSession, found: SkillAccess) -> list[SkillVersionSummary]:
    found = await _hold(session, found)
    versions = await _versions(session, found.skill.id)
    numbers = {version.id: version.number for version in versions}
    people = await _people(
        session, found.principal, [u for v in versions for u in _version_people(v)]
    )
    published = await _published(session, found.skill, versions)
    published_id = published.id if published else None
    return [_summary(version, numbers, people, published_id) for version in versions]


async def _revision_summary(
    session: AsyncSession,
    principal: Principal,
    version: SkillVersion,
    kept: SkillRevision,
    numbers: dict[uuid.UUID, int],
) -> SkillVersionSummary:
    """An earlier revision of a proposal as it stood when the next one replaced it: never
    approved, so never published."""
    people = await _people(
        session, principal, [kept.proposed_by_id, kept.reviewer_id, kept.decided_by_id]
    )
    return SkillVersionSummary(
        id=version.id,
        number=version.number,
        revision=kept.revision,
        state=kept.state or SkillVersionState.IN_REVIEW,
        content_hash=kept.content_hash,
        note=kept.note,
        rollback_of_number=numbers.get(kept.rollback_of_id) if kept.rollback_of_id else None,
        base_number=numbers.get(kept.base_version_id) if kept.base_version_id else None,
        proposed_by=_person(people, kept.proposed_by_id),
        proposed_at=kept.proposed_at,
        reviewer=_person(people, kept.reviewer_id),
        decided_by=_person(people, kept.decided_by_id),
        decided_at=kept.decided_at,
        decision_note=kept.decision_note,
        approved_hash=None,
        suspended_at=None,
        suspended_by=None,
        published=False,
    )


async def version_out(
    session: AsyncSession, found: SkillAccess, version: SkillVersion, revision: int | None = None
) -> SkillVersionOut:
    """A version with its content; ``revision`` an earlier revision of a proposal."""
    found = await _hold(session, found)
    versions = await _versions(session, found.skill.id)
    version = next(v for v in versions if v.id == version.id)
    numbers = {v.id: v.number for v in versions}
    published = await _published(session, found.skill, versions)
    if revision is None or revision == version.revision:
        snapshot = await version_snapshot(session, version)
        people = await _people(session, found.principal, _version_people(version))
        summary = _summary(version, numbers, people, published.id if published else None)
        authors = list(version.author_ids)
    else:
        kept = await _kept_revision(session, version, revision)
        if kept is None:
            raise _version_not_found()
        snapshot = await _revision_snapshot(session, version, kept)
        summary = await _revision_summary(session, found.principal, version, kept, numbers)
        # What was shown is what a decision on it names: an earlier revision has its own hash.
        summary.content_hash = content.content_hash(snapshot)
        authors = list(kept.author_ids)
    return SkillVersionOut(
        **summary.model_dump(),
        skill_id=version.skill_id,
        shown_revision=revision if revision is not None else version.revision,
        slug=snapshot.slug,
        name=snapshot.name,
        description=snapshot.description,
        body=snapshot.body,
        skill_md=content.render_skill_md(snapshot.slug, snapshot.description, snapshot.body),
        files=_files_out(dict(snapshot.files)),
        author_ids=authors,
    )


async def diff(
    session: AsyncSession,
    found: SkillAccess,
    from_id: uuid.UUID | None,
    to_id: uuid.UUID | None,
) -> SkillDiff:
    """Two versions of the skill compared, or a version with the draft (``to_id`` None).
    A missing ``from_id`` compares with nothing."""
    found = await _hold(session, found)
    versions = {version.id: version for version in await _versions(session, found.skill.id)}
    for version_id in (from_id, to_id):
        if version_id is not None and version_id not in versions:
            raise _version_not_found()
    before = await version_snapshot(session, versions[from_id]) if from_id is not None else None
    after = (
        await version_snapshot(session, versions[to_id])
        if to_id is not None
        else await draft_snapshot(session, found.skill)
    )
    return SkillDiff(
        from_number=versions[from_id].number if from_id is not None else None,
        to_number=versions[to_id].number if to_id is not None else None,
        from_name=before.name if before is not None else None,
        to_name=after.name,
        files=_file_changes(content.all_files(before) if before else {}, content.all_files(after)),
    )


# --- Creating and editing the draft -------------------------------------------


def _keep_draft(
    session: AsyncSession, skill: Skill, changed: dict[str, str | None], editor_id: uuid.UUID
) -> None:
    """Keep the save of the draft that made its current revision, in its transaction."""
    session.add(
        SkillDraftRevision(
            skill_id=skill.id,
            revision=skill.draft_revision,
            slug=skill.slug,
            name=skill.name,
            description=skill.description,
            body=skill.body,
            files=changed,
            editor_id=editor_id,
        )
    )


async def list_draft_revisions(
    session: AsyncSession, found: SkillAccess
) -> list[SkillDraftRevisionSummary]:
    """The saves of the draft, newest first."""
    found = await _hold(session, found)
    rows = (
        await session.execute(
            select(
                SkillDraftRevision.revision,
                SkillDraftRevision.editor_id,
                SkillDraftRevision.created_at,
            )
            .where(SkillDraftRevision.skill_id == found.skill.id)
            .order_by(SkillDraftRevision.revision.desc())
        )
    ).all()
    people = await _people(session, found.principal, [row.editor_id for row in rows])
    return [
        SkillDraftRevisionSummary(
            revision=row.revision,
            editor=_person(people, row.editor_id),
            saved_at=row.created_at,
        )
        for row in rows
    ]


async def draft_revision_out(
    session: AsyncSession, found: SkillAccess, revision: int
) -> SkillDraftRevisionOut:
    """The draft as a save left it, to read back or copy from."""
    found = await _hold(session, found)
    kept = await session.scalar(
        select(SkillDraftRevision)
        .where(
            SkillDraftRevision.skill_id == found.skill.id,
            SkillDraftRevision.revision == revision,
        )
        .options(undefer(SkillDraftRevision.body))
    )
    if kept is None:
        raise ApiError(404, "skill.draft_revision_not_found", "Draft revision not found")
    files: dict[str, str] = {}
    for changed in await session.scalars(
        select(SkillDraftRevision.files)
        .where(
            SkillDraftRevision.skill_id == found.skill.id,
            SkillDraftRevision.revision <= revision,
        )
        .order_by(SkillDraftRevision.revision)
    ):
        for path, text in changed.items():
            if text is None:
                files.pop(path, None)
            else:
                files[path] = text
    people = await _people(session, found.principal, [kept.editor_id])
    return SkillDraftRevisionOut(
        revision=kept.revision,
        editor=_person(people, kept.editor_id),
        saved_at=kept.created_at,
        slug=kept.slug,
        name=kept.name,
        description=kept.description,
        body=kept.body,
        skill_md=content.render_skill_md(kept.slug, kept.description, kept.body),
        files=_files_out(files),
    )


async def _project_access(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> tuple[ProjectAccess, Project]:
    """The caller's access to a project held by :func:`_lock_projects`, checked again once
    their membership is held too, with the project as it is now."""
    access = await permissions.require_project_access(session, principal, project_id, Role.EDITOR)
    project = await session.get_one(Project, project_id, populate_existing=True)
    return access, project


async def _ensure_room(session: AsyncSession, project_id: uuid.UUID) -> None:
    count = await session.scalar(
        select(func.count())
        .select_from(Skill)
        .where(Skill.project_id == project_id, Skill.trashed_at.is_(None))
    )
    if (count or 0) >= content.MAX_SKILLS_PER_PROJECT:
        raise _conflict(
            "skill.limit_reached",
            "A project has at most 100 skills",
            limit=content.MAX_SKILLS_PER_PROJECT,
        )


async def _ensure_slug_free(
    session: AsyncSession, project_id: uuid.UUID, slug: str, except_id: uuid.UUID | None = None
) -> None:
    stmt = select(Skill.id).where(Skill.project_id == project_id, Skill.slug == slug)
    if except_id is not None:
        stmt = stmt.where(Skill.id != except_id)
    if await session.scalar(stmt) is not None:
        raise _slug_taken()


async def reads_every_skill(
    session: AsyncSession, principal: Principal, access: ProjectAccess
) -> bool:
    """Whether the caller reads any skill the project can hold, whatever it holds: one at
    every level from the default level of the project up, under the content policies of
    extensions too. Answered from levels and access only, never from the skills there."""
    project = await session.get_one(Project, access.project_id)
    ranks = {
        project.default_level_rank,
        *await session.scalars(
            select(ConfidentialityLevel.rank).where(
                ConfidentialityLevel.workspace_id == access.workspace_id,
                ConfidentialityLevel.rank >= project.default_level_rank,
            )
        ),
    }
    if not registry.scope_policies:
        return access.clearance_rank >= max(ranks)
    # A policy is written against the scope of one principal: ask for each level.
    scope = permissions.access_scope_cte(principal, project_id=access.project_id)
    for rank in sorted(ranks):
        visible = permissions.content_visible(
            principal, scope, literal(access.project_id), literal(rank)
        )
        if await session.scalar(select(scope.c.project_id).where(visible)) is None:
            return False
    return True


async def _agent_name(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    asked: str | None,
    derived: str,
) -> str:
    """The agent name of a new skill, unique in its project, trashed skills included.

    Taken or free is answered only to who reads every skill the project can hold: to anyone
    else it would tell about skills they cannot read. They cannot ask for a name, and the
    one derived for them carries a random suffix, whether or not the plain one is free.
    """
    if await reads_every_skill(session, principal, access):
        return asked if asked is not None else derived
    if asked is not None:
        raise _slug_not_choosable()
    base = derived[: content.MAX_SLUG_LENGTH - 7].rstrip("-")
    return f"{base}-{secrets.token_hex(3)}"


def _slug_not_choosable() -> ApiError:
    return ApiError(
        403,
        "skill.slug_choice_not_allowed",
        "Only someone who reads every confidentiality level of the workspace chooses an agent"
        " name; otherwise it is derived from the name",
    )


def _check_limits(snapshot: Snapshot) -> str:
    with _content_rules():
        content.check_snapshot(snapshot)
    return content.content_hash(snapshot)


def _with_editor(editor_ids: list[uuid.UUID], user_id: uuid.UUID) -> list[uuid.UUID]:
    return editor_ids if user_id in editor_ids else [*editor_ids, user_id]


async def _new_skill(
    session: AsyncSession,
    access: ProjectAccess,
    project: Project,
    snapshot: Snapshot,
    level_rank: int,
    duplicated_from_id: uuid.UUID | None = None,
    editor_ids: list[uuid.UUID] | None = None,
) -> Skill:
    await _ensure_room(session, project.id)
    with _content_rules():
        content.check_slug(snapshot.slug)
    await _ensure_slug_free(session, project.id, snapshot.slug)
    draft_hash = _check_limits(snapshot)
    skill = Skill(
        workspace_id=project.workspace_id,
        project_id=project.id,
        level_rank=level_rank,
        slug=snapshot.slug,
        name=snapshot.name,
        description=snapshot.description,
        body=snapshot.body,
        draft_hash=draft_hash,
        draft_editor_ids=editor_ids or [access.user_id],
        duplicated_from_id=duplicated_from_id,
        created_by_id=access.user_id,
        updated_by_id=access.user_id,
    )
    session.add(skill)
    with raise_on_unique({"uq_skills_project_id_slug": _slug_taken}):
        await session.flush()
    session.add_all(
        SkillDraftFile(
            skill_id=skill.id,
            path=path,
            content=text,
            sha256=content.sha256(text),
            size=content.size_of(text),
        )
        for path, text in snapshot.files.items()
    )
    _keep_draft(session, skill, dict(snapshot.files), access.user_id)
    await session.flush()
    return skill


async def _ensure_readable(session: AsyncSession, principal: Principal, skill: Skill) -> None:
    """A new skill its maker would not read, under the content policies of extensions, is
    not made: once committed they could neither see it nor take it away."""
    if await find_skill(session, principal, skill.id) is None:
        raise ApiError(
            403,
            "skill.not_readable",
            "A content policy keeps you from reading a skill there",
        )


def _level_below_project() -> ApiError:
    return _conflict(
        "skill.level_below_project",
        "A skill cannot be less confidential than the default level of its project",
    )


async def create_skill(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    payload: SkillCreate,
    *,
    min_level_rank: int | None = None,
) -> Skill:
    """A new skill with its draft, at the default level of the project unless told a higher
    one. ``min_level_rank`` raises the default level, as the project is once locked."""
    if not await _lock_projects(session, [access.project_id], write=True):
        raise ApiError(404, "project.not_found", "Project not found")
    await permissions.lock_membership(session, principal, access.workspace_id)
    access, project = await _project_access(session, principal, access.project_id)
    level_rank = payload.level_rank
    if level_rank is None and min_level_rank is not None:
        level_rank = max(min_level_rank, project.default_level_rank)
        await ensure_level_exists(session, access.workspace_id, level_rank)
    elif level_rank is None:
        level_rank = project.default_level_rank
    else:
        if level_rank < project.default_level_rank:
            raise _level_below_project()
        await ensure_level_exists(session, access.workspace_id, level_rank)
    permissions.ensure_can_assign_level(access, level_rank)
    files: dict[str, str] = {}
    with _content_rules():
        for file in payload.files:
            files[file.path] = content.from_api(file.path, file.content)
            content.check_file(file.path, files[file.path])
    snapshot = Snapshot(
        await _agent_name(session, principal, access, payload.slug, content.slugify(payload.name)),
        payload.name,
        payload.description,
        payload.body,
        files,
    )
    skill = await _new_skill(session, access, project, snapshot, level_rank)
    await _ensure_readable(session, principal, skill)
    await events.emit(
        session,
        "skill.create",
        workspace_id=skill.workspace_id,
        target_type="skill",
        target_id=skill.id,
        metadata={"project_id": skill.project_id, "level_rank": level_rank},
        payload={"name": skill.name, "slug": skill.slug},
    )
    return skill


async def update_draft(
    session: AsyncSession, found: SkillAccess, payload: SkillDraftUpdate
) -> None:
    """Save the draft (autosave). Nothing a client receives changes until a version is approved."""
    found = await get_skill(
        session, found.principal, found.skill.id, Role.EDITOR, in_trash=False, lock=True
    )
    skill = found.skill
    if payload.expected_revision != skill.draft_revision:
        raise _conflict(
            "skill.draft_conflict",
            "The draft was saved by somebody else in the meantime",
            draft_revision=skill.draft_revision,
        )
    rows = {row.path: row for row in await _draft_files(session, skill.id)}
    files = {path: row.content for path, row in rows.items()}
    for path in payload.delete_paths:
        files.pop(path, None)
    with _content_rules():
        for file in payload.put_files:
            files[file.path] = content.from_api(file.path, file.content)
            content.check_file(file.path, files[file.path])
    slug = skill.slug
    if payload.slug is not None and payload.slug != skill.slug:
        versions = await _versions(session, skill.id)
        if _latest_approved(versions) is not None or _open(versions) is not None:
            raise _conflict(
                "skill.slug_locked",
                "The agent name is fixed once a version is approved, and while one is proposed",
            )
        if not await reads_every_skill(session, found.principal, found.access):
            raise _slug_not_choosable()
        with _content_rules():
            content.check_slug(payload.slug)
        await _ensure_slug_free(session, skill.project_id, payload.slug, skill.id)
        slug = payload.slug
    snapshot = Snapshot(
        slug,
        payload.name if payload.name is not None else skill.name,
        payload.description if payload.description is not None else skill.description,
        payload.body if payload.body is not None else skill.body,
        files,
    )
    draft_hash = _check_limits(snapshot)
    if draft_hash == skill.draft_hash:
        return
    # What this save changes, taken before the rows are written over.
    changed: dict[str, str | None] = {
        **{path: None for path in rows if path not in files},
        **{
            path: text
            for path, text in files.items()
            if path not in rows or rows[path].content != text
        },
    }
    for path, row in rows.items():
        if path not in files:
            await session.delete(row)
        elif files[path] != row.content:
            row.content = files[path]
            row.sha256 = content.sha256(row.content)
            row.size = content.size_of(row.content)
    session.add_all(
        SkillDraftFile(
            skill_id=skill.id,
            path=path,
            content=text,
            sha256=content.sha256(text),
            size=content.size_of(text),
        )
        for path, text in files.items()
        if path not in rows
    )
    skill.slug = snapshot.slug
    skill.name = snapshot.name
    skill.description = snapshot.description
    skill.body = snapshot.body
    skill.draft_hash = draft_hash
    skill.draft_revision += 1
    _keep_draft(session, skill, changed, found.principal.user_id)
    skill.draft_editor_ids = _with_editor(list(skill.draft_editor_ids), found.principal.user_id)
    skill.updated_by_id = found.principal.user_id
    skill.updated_at = _now()
    with raise_on_unique({"uq_skills_project_id_slug": _slug_taken}):
        await session.flush()
    await events.emit(
        session,
        "skill.change_draft",
        workspace_id=skill.workspace_id,
        target_type="skill",
        target_id=skill.id,
        metadata={"draft_revision": skill.draft_revision},
        audit=False,
    )


# --- Imports from a zip ---------------------------------------------------------


def _import_invalid(problems: list[importing.Problem]) -> ApiError:
    return ApiError(
        422,
        "skill.import_invalid",
        "The zip cannot be imported as a skill",
        params={"errors": [problem.out() for problem in problems]},
    )


def _read_archive(data: bytes, *, new_skill: bool) -> importing.Imported:
    try:
        return importing.read_archive(data, new_skill=new_skill)
    except importing.ArchiveError as error:
        raise _import_invalid(error.problems) from error


# What the editor's checks of a whole draft refuse: for an import, one more problem of the zip.
_CONTENT_CODES = {
    "skill.file_too_large",
    "skill.too_large",
    "skill.too_many_files",
    "skill.file_type_not_allowed",
    "skill.file_path_invalid",
    "skill.file_path_conflict",
    "skill.slug_invalid",
    "skill.slug_reserved",
    "skill.slug_unportable",
}


@contextmanager
def _as_problems(imported: importing.Imported) -> Iterator[None]:
    """The checks of the draft as saved, with the agent name it gets, refused like the zip:
    a skill near a limit can cross it with that name in SKILL.md."""
    try:
        yield
    except ApiError as error:
        if error.code not in _CONTENT_CODES:
            raise
        params = dict(error.params or {})
        path = params.pop("path", None)
        problem = importing.Problem(
            error.code, str(error.detail), str(path) if path is not None else None, params
        )
        raise _import_invalid([importing.named_in_zip(problem, imported.root)]) from error


def _display_name(slug: str) -> str:
    """A name to show for an agent name, e.g. ``release-notes`` -> ``Release notes``."""
    text = slug.replace("-", " ")
    return text[:1].upper() + text[1:]


def _files_in(files: dict[str, str]) -> list[SkillFileIn]:
    return [SkillFileIn(path=path, content=text) for path, text in files.items()]


def _refused_content(error: ValidationError) -> ApiError:
    return _import_invalid(
        [importing.Problem("skill.archive_invalid", "The zip holds content Syna refuses")]
    )


async def import_skill(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    data: bytes,
    *,
    min_level_rank: int | None = None,
) -> tuple[Skill, list[str]]:
    """A new skill from a zip in the Agent Skills format, as a draft that goes through the
    usual review: :func:`create_skill` with what the archive holds. Its agent name is the
    name of the front matter for whoever may choose one, else derived from it as usual. It
    is at the default level of the project, or at ``min_level_rank`` when that is higher.
    With it, the paths of the zip left out (:attr:`importing.Imported.skipped`)."""
    imported = _read_archive(data, new_skill=True)
    try:
        payload = SkillCreate(
            name=_display_name(imported.name),
            slug=imported.name if await reads_every_skill(session, principal, access) else None,
            description=imported.description,
            body=imported.body,
            files=_files_in(imported.files),
        )
    except ValidationError as error:
        raise _refused_content(error) from error
    with _as_problems(imported):
        skill = await create_skill(
            session, principal, access, payload, min_level_rank=min_level_rank
        )
    return skill, list(imported.skipped)


async def import_draft(
    session: AsyncSession, found: SkillAccess, data: bytes, expected_revision: int | None
) -> list[str]:
    """Replace the draft of a skill with a zip in the Agent Skills format, as a save of the
    draft (:func:`update_draft`): the description, the instructions and every file. The
    skill keeps its name and agent name; files the zip lacks are removed from the draft.
    The paths of the zip left out (:attr:`importing.Imported.skipped`)."""
    imported = _read_archive(data, new_skill=False)
    current = {row.path for row in await _draft_files(session, found.skill.id)}
    try:
        payload = SkillDraftUpdate(
            expected_revision=(
                found.skill.draft_revision if expected_revision is None else expected_revision
            ),
            description=imported.description,
            body=imported.body,
            put_files=_files_in(imported.files),
            delete_paths=sorted(current - set(imported.files)),
        )
    except ValidationError as error:
        raise _refused_content(error) from error
    with _as_problems(imported):
        await update_draft(session, found, payload)
    return list(imported.skipped)


# --- Proposals and decisions --------------------------------------------------


async def eligible_reviewers(session: AsyncSession, skill: Skill) -> list[uuid.UUID]:
    """The admins of the project who read the skill, authors of the version included."""
    overview = permissions.workspace_access_overview(skill.workspace_id).subquery()
    rows = await session.scalars(
        select(overview.c.user_id)
        .where(
            overview.c.project_id == skill.project_id,
            overview.c.role.in_((Role.ADMIN, Role.OWNER)),
            overview.c.clearance_rank >= skill.level_rank,
        )
        .order_by(overview.c.user_id)
    )
    candidates = list(rows)
    # As they read at a browser where they decide, verified if the workspace requires it.
    readers = await permissions.readers_of(
        session,
        skill.workspace_id,
        skill.project_id,
        skill.level_rank,
        candidates,
        two_step_verified=True,
    )
    return [user_id for user_id in candidates if user_id in readers]


async def _check_reviewer(
    session: AsyncSession, skill: Skill, reviewer_id: uuid.UUID | None
) -> None:
    if reviewer_id is None:
        return
    if reviewer_id not in await eligible_reviewers(session, skill):
        raise ApiError(
            422, "skill.reviewer_not_eligible", "The reviewer must be an admin of the project"
        )


async def _take_snapshot(
    session: AsyncSession, version: SkillVersion, snapshot: Snapshot, content_hash: str
) -> None:
    """Store the snapshot as the current revision of the version, keeping earlier ones, with
    who proposed and wrote it as the version now says."""
    version.slug = snapshot.slug
    version.name = snapshot.name
    version.description = snapshot.description
    version.body = snapshot.body
    version.content_hash = content_hash
    if version.id is None:
        session.add(version)
        await session.flush()
    session.add(
        SkillRevision(
            version_id=version.id,
            revision=version.revision,
            slug=snapshot.slug,
            name=snapshot.name,
            description=snapshot.description,
            body=snapshot.body,
            content_hash=content_hash,
            note=version.note,
            author_ids=list(version.author_ids),
            proposed_by_id=version.proposed_by_id,
            proposed_at=version.proposed_at,
            reviewer_id=version.reviewer_id,
            rollback_of_id=version.rollback_of_id,
            base_version_id=version.base_version_id,
        )
    )
    session.add_all(
        SkillVersionFile(
            version_id=version.id,
            revision=version.revision,
            path=path,
            content=text,
            sha256=content.sha256(text),
            size=content.size_of(text),
        )
        for path, text in snapshot.files.items()
    )


async def _content_authors(
    session: AsyncSession, skill_id: uuid.UUID, content_hash: str
) -> list[uuid.UUID]:
    """Who wrote any revision that had this content: proposing it again, or bringing it back,
    never makes it someone else's work they could approve."""
    rows = await session.scalars(
        select(SkillRevision.author_ids)
        .join(SkillVersion, SkillVersion.id == SkillRevision.version_id)
        .where(SkillVersion.skill_id == skill_id, SkillRevision.content_hash == content_hash)
    )
    return list(dict.fromkeys(author for ids in rows for author in ids))


def _withheld(latest: SkillVersion) -> bool:
    """Whether clients no longer receive the last approved version, whatever its content:
    it is suspended, or who approved it is no longer recorded."""
    return latest.suspended_at is not None or latest.approved_by_id is None


def _compared_with(latest: SkillVersion | None) -> SkillVersion | None:
    """What a new proposal is reviewed against: what clients receive. Once the last approved
    version is withheld (:func:`_withheld`) that is nothing, so every file of it is seen
    again before it comes back."""
    return latest if latest is not None and not _withheld(latest) else None


def _invalid(issues: list[content.Issue]) -> ApiError:
    return ApiError(
        422,
        "skill.invalid",
        "The skill is not ready to be proposed",
        params={
            "issues": [
                {"code": issue.code, "severity": issue.severity, "path": issue.path}
                for issue in issues
            ]
        },
    )


async def propose(
    session: AsyncSession,
    found: SkillAccess,
    *,
    expected_revision: int | None,
    note: str,
    reviewer_id: uuid.UUID | None,
) -> SkillVersion:
    """Propose the draft as a new version, or revise the open proposal with it. At a
    browser only: an agent writes drafts, a person puts them up for approval."""
    permissions.ensure_browser_session(found.principal)
    found = await get_skill(
        session, found.principal, found.skill.id, Role.EDITOR, in_trash=False, lock=True
    )
    skill = found.skill
    user_id = found.principal.user_id
    if expected_revision is not None and expected_revision != skill.draft_revision:
        raise _conflict(
            "skill.draft_conflict",
            "The draft was saved by somebody else in the meantime",
            draft_revision=skill.draft_revision,
        )
    snapshot = await draft_snapshot(session, skill)
    errors = [issue for issue in content.validate(snapshot) if issue.severity == "error"]
    if errors:
        raise _invalid(errors)
    draft_hash = _check_limits(snapshot)
    versions = await _versions(session, skill.id)
    latest = _latest_approved(versions)
    proposal = _open(versions)
    authors = list(
        dict.fromkeys(
            [
                *_with_editor(list(skill.draft_editor_ids), user_id),
                *await _content_authors(session, skill.id, draft_hash),
            ]
        )
    )
    if proposal is not None:
        if proposal.content_hash == draft_hash and proposal.state is SkillVersionState.IN_REVIEW:
            raise _conflict("skill.no_changes", "The proposal already has this content")
        authors = list(dict.fromkeys([*proposal.author_ids, *authors]))
        await _check_reviewer(session, skill, reviewer_id)
        if reviewer_id is not None:
            proposal.reviewer_id = reviewer_id
        elif proposal.reviewer_id is not None and proposal.reviewer_id not in (
            await eligible_reviewers(session, skill)
        ):
            # Asked once, kept while they can still approve it, authors included.
            proposal.reviewer_id = None
        # The revision it replaces keeps where its review stood.
        await session.execute(
            update(SkillRevision)
            .where(
                SkillRevision.version_id == proposal.id,
                SkillRevision.revision == proposal.revision,
            )
            .values(
                state=proposal.state,
                base_version_id=proposal.base_version_id,
                decided_by_id=proposal.decided_by_id,
                decided_at=proposal.decided_at,
                decision_note=proposal.decision_note,
            )
        )
        proposal.revision += 1
        proposal.state = SkillVersionState.IN_REVIEW
        proposal.rollback_of_id = None
        proposal.author_ids = authors
        proposal.proposed_by_id = user_id
        proposal.proposed_at = _now()
        proposal.decided_by_id = None
        proposal.decided_at = None
        proposal.decision_note = ""
        if note:
            proposal.note = note
        await _take_snapshot(session, proposal, snapshot, draft_hash)
        version = proposal
        action = "skill.revise"
    else:
        if latest is not None and latest.content_hash == draft_hash and not _withheld(latest):
            raise _conflict("skill.no_changes", "The approved version already has this content")
        await _check_reviewer(session, skill, reviewer_id)
        version = SkillVersion(
            skill_id=skill.id,
            number=(versions[0].number if versions else 0) + 1,
            revision=1,
            state=SkillVersionState.IN_REVIEW,
            base_version_id=base.id if (base := _compared_with(latest)) else None,
            note=note,
            author_ids=authors,
            proposed_by_id=user_id,
            proposed_at=_now(),
            reviewer_id=reviewer_id,
        )
        await _take_snapshot(session, version, snapshot, draft_hash)
        action = "skill.propose"
    # The editors are authors of the proposal now; a withdrawal gives them back to the draft.
    skill.draft_editor_ids = []
    await session.flush()
    await events.emit(
        session,
        action,
        workspace_id=skill.workspace_id,
        target_type="skill",
        target_id=skill.id,
        metadata={
            "version": version.number,
            "version_id": version.id,
            "revision": version.revision,
            "content_hash": version.content_hash,
            "reviewer_id": version.reviewer_id,
        },
        payload={"note": note},
    )
    return version


async def rollback(
    session: AsyncSession,
    found: SkillAccess,
    *,
    version_id: uuid.UUID,
    note: str,
    reviewer_id: uuid.UUID | None,
) -> SkillVersion:
    """Propose an approved version again, as a new version that needs an approval. At a
    browser only, as a proposal of the draft."""
    permissions.ensure_browser_session(found.principal)
    found = await get_skill(
        session, found.principal, found.skill.id, Role.EDITOR, in_trash=False, lock=True
    )
    skill = found.skill
    versions = await _versions(session, skill.id)
    target = next((version for version in versions if version.id == version_id), None)
    if target is None:
        raise _version_not_found()
    if target.state is not SkillVersionState.APPROVED:
        raise _conflict("skill.rollback_not_approved", "Only an approved version is brought back")
    if _open(versions) is not None:
        raise _conflict(
            "skill.proposal_open", "Withdraw or decide the open proposal before rolling back"
        )
    latest = _latest_approved(versions)
    assert latest is not None
    if latest.content_hash == target.content_hash and not _withheld(latest):
        raise _conflict("skill.no_changes", "The approved version already has this content")
    snapshot = await version_snapshot(session, target)
    content_hash = _check_limits(snapshot)
    # Who wrote what comes back does not approve it again.
    authors = list(
        dict.fromkeys(
            [
                *target.author_ids,
                *await _content_authors(session, skill.id, target.content_hash),
                found.principal.user_id,
            ]
        )
    )
    await _check_reviewer(session, skill, reviewer_id)
    version = SkillVersion(
        skill_id=skill.id,
        number=versions[0].number + 1,
        revision=1,
        state=SkillVersionState.IN_REVIEW,
        base_version_id=base.id if (base := _compared_with(latest)) else None,
        rollback_of_id=target.id,
        note=note,
        author_ids=authors,
        proposed_by_id=found.principal.user_id,
        proposed_at=_now(),
        reviewer_id=reviewer_id,
        # The draft follows the rollback once approved only when it held nothing newer
        # than what clients received, and nobody saves it in between.
        draft_revision=skill.draft_revision if skill.draft_hash == latest.content_hash else None,
    )
    await _take_snapshot(session, version, snapshot, content_hash)
    await session.flush()
    await events.emit(
        session,
        "skill.rollback",
        workspace_id=skill.workspace_id,
        target_type="skill",
        target_id=skill.id,
        metadata={
            "version": version.number,
            "version_id": version.id,
            "revision": version.revision,
            "content_hash": version.content_hash,
            "rollback_of": target.number,
            "reviewer_id": reviewer_id,
        },
        payload={"note": note},
    )
    return version


async def _changes(session: AsyncSession, version: SkillVersion) -> list[content.FileChange]:
    """The files the version changes against the version it was compared with."""
    base = (
        await session.get(SkillVersion, version.base_version_id)
        if version.base_version_id
        else None
    )
    old = content.all_files(await version_snapshot(session, base)) if base else {}
    new = content.all_files(await version_snapshot(session, version))
    return [change for change in content.compare(old, new) if change.status != "unchanged"]


async def _marks(
    session: AsyncSession, version_id: uuid.UUID, user_id: uuid.UUID
) -> dict[str, str | None]:
    rows = await session.execute(
        select(SkillReviewMark.path, SkillReviewMark.sha256).where(
            SkillReviewMark.version_id == version_id, SkillReviewMark.user_id == user_id
        )
    )
    return dict(rows.all())


def _unseen(changes: list[content.FileChange], marks: dict[str, str | None]) -> list[str]:
    return [
        change.path
        for change in changes
        if change.path not in marks or marks[change.path] != change.sha256
    ]


def _at_browser(principal: Principal) -> bool:
    return principal.token_id is None and principal.session_id is not None


def _blockers(found: SkillAccess, version: SkillVersion) -> list[str]:
    blockers = []
    if version.state is not SkillVersionState.IN_REVIEW:
        blockers.append("not_open")
    if not found.access.role.at_least(Role.ADMIN):
        blockers.append("not_admin")
    if not _at_browser(found.principal):
        blockers.append("browser_session_required")
    return blockers


async def _decide(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID, content_hash: str
) -> tuple[SkillAccess, SkillVersion]:
    """The checks an approval and a request for changes share."""
    found, version = await get_version(session, principal, version_id, Role.ADMIN, lock=True)
    if not _at_browser(principal):
        raise ApiError(403, "auth.session_required", "This endpoint requires a browser session")
    if version.state is not SkillVersionState.IN_REVIEW:
        raise _conflict("skill.not_in_review", "This version is not waiting for a review")
    if content_hash != version.content_hash:
        raise _conflict(
            "skill.content_changed",
            "The proposal changed since you opened it",
            content_hash=version.content_hash,
        )
    return found, version


async def approve(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID, content_hash: str, note: str
) -> tuple[SkillAccess, SkillVersion]:
    """Approve a proposal for the exact content the reviewer saw: it becomes what clients get."""
    found, version = await _decide(session, principal, version_id, content_hash)
    if content.content_hash(await version_snapshot(session, version)) != version.content_hash:
        raise _conflict(
            "skill.content_changed",
            "The proposal changed since you opened it",
            content_hash=version.content_hash,
        )
    skill = found.skill
    if version.slug != skill.slug:
        raise _conflict(
            "skill.slug_changed", "The agent name of the skill changed since it was proposed"
        )
    # Its folder could not be written everywhere: a copy under another name is approved.
    if not content.portable_slug(version.slug):
        raise _conflict(
            "skill.slug_unportable",
            "The agent name is a device name on Windows: duplicate the skill under another one",
        )
    version.state = SkillVersionState.APPROVED
    version.decided_by_id = principal.user_id
    version.decided_at = _now()
    version.decision_note = note
    version.approved_hash = version.content_hash
    version.approved_by_id = principal.user_id
    version.approved_project_id = skill.project_id
    if (
        version.rollback_of_id is not None
        and version.draft_revision is not None
        and version.draft_revision == skill.draft_revision
    ):
        # Nobody saved the draft since the rollback was proposed: it follows, so the
        # editor starts from what clients now receive.
        await _replace_draft(
            session, skill, await version_snapshot(session, version), principal.user_id
        )
    await session.flush()
    await events.emit(
        session,
        "skill.approve",
        workspace_id=skill.workspace_id,
        target_type="skill",
        target_id=skill.id,
        metadata={
            "version": version.number,
            "version_id": version.id,
            "revision": version.revision,
            "content_hash": version.content_hash,
        },
        payload={"note": note},
    )
    return found, version


async def _replace_draft(
    session: AsyncSession, skill: Skill, snapshot: Snapshot, editor_id: uuid.UUID
) -> None:
    before = {row.path: row.content for row in await _draft_files(session, skill.id)}
    await session.execute(delete(SkillDraftFile).where(SkillDraftFile.skill_id == skill.id))
    session.add_all(
        SkillDraftFile(
            skill_id=skill.id,
            path=path,
            content=text,
            sha256=content.sha256(text),
            size=content.size_of(text),
        )
        for path, text in snapshot.files.items()
    )
    skill.name = snapshot.name
    skill.description = snapshot.description
    skill.body = snapshot.body
    skill.draft_hash = content.content_hash(snapshot)
    skill.draft_revision += 1
    _keep_draft(
        session,
        skill,
        {
            **{path: None for path in before if path not in snapshot.files},
            **{path: text for path, text in snapshot.files.items() if before.get(path) != text},
        },
        editor_id,
    )


async def request_changes(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID, content_hash: str, note: str
) -> tuple[SkillAccess, SkillVersion]:
    found, version = await _decide(session, principal, version_id, content_hash)
    version.state = SkillVersionState.CHANGES_REQUESTED
    version.decided_by_id = principal.user_id
    version.decided_at = _now()
    version.decision_note = note
    await session.flush()
    await events.emit(
        session,
        "skill.request_changes",
        workspace_id=found.skill.workspace_id,
        target_type="skill",
        target_id=found.skill.id,
        metadata={
            "version": version.number,
            "version_id": version.id,
            "revision": version.revision,
            "content_hash": version.content_hash,
        },
        payload={"note": note},
    )
    return found, version


async def withdraw(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID
) -> tuple[SkillAccess, SkillVersion]:
    """Withdraw an open proposal: its authors and the admins can."""
    found, version = await get_version(session, principal, version_id, Role.EDITOR, lock=True)
    if version.state not in OPEN_STATES:
        raise _conflict("skill.not_open", "This version is not an open proposal")
    if principal.user_id not in version.author_ids and not found.access.role.at_least(Role.ADMIN):
        raise ApiError(
            403,
            "permission.role_required",
            "This action requires the admin role",
            params={"role": "admin"},
        )
    version.state = SkillVersionState.WITHDRAWN
    version.decided_by_id = principal.user_id
    version.decided_at = _now()
    if version.rollback_of_id is None:
        # What they wrote is still in the draft: they stay its authors when it is proposed again.
        found.skill.draft_editor_ids = list(
            dict.fromkeys([*found.skill.draft_editor_ids, *version.author_ids])
        )
    await session.flush()
    await events.emit(
        session,
        "skill.withdraw",
        workspace_id=found.skill.workspace_id,
        target_type="skill",
        target_id=found.skill.id,
        metadata={
            "version": version.number,
            "version_id": version.id,
            "revision": version.revision,
            "content_hash": version.content_hash,
        },
    )
    return found, version


async def _compare_open_proposals_with_nothing(
    session: AsyncSession, skill_ids: Collection[uuid.UUID] | Select
) -> None:
    """Once what clients received is suspended, an open proposal is reviewed against nothing,
    as a new one would be (:func:`_compared_with`): every file of it is seen again, the
    marks given against the suspended version void, before it can be approved."""
    rebased = list(
        await session.scalars(
            update(SkillVersion)
            .where(
                SkillVersion.skill_id.in_(skill_ids),
                SkillVersion.state.in_(OPEN_STATES),
                SkillVersion.base_version_id.is_not(None),
            )
            .values(base_version_id=None)
            .returning(SkillVersion.id)
            .execution_options(synchronize_session="fetch")
        )
    )
    if rebased:
        await session.execute(
            delete(SkillReviewMark).where(SkillReviewMark.version_id.in_(rebased))
        )


async def suspend(session: AsyncSession, found: SkillAccess) -> SkillVersion:
    """Take the published version away from every client at once, without an approval.

    Nothing older comes back in its place: that is a rollback, which is approved.
    """
    found = await get_skill(session, found.principal, found.skill.id, Role.ADMIN, lock=True)
    latest = _latest_approved(await _versions(session, found.skill.id))
    if latest is None or latest.suspended_at is not None:
        raise _conflict("skill.nothing_published", "No published version to suspend")
    latest.suspended_at = _now()
    latest.suspended_by_id = found.principal.user_id
    await session.flush()
    await _compare_open_proposals_with_nothing(session, [found.skill.id])
    await events.emit(
        session,
        "skill.suspend",
        workspace_id=found.skill.workspace_id,
        target_type="skill",
        target_id=found.skill.id,
        metadata={
            "version": latest.number,
            "version_id": latest.id,
            "revision": latest.revision,
            "content_hash": latest.content_hash,
        },
    )
    return latest


async def leave_project(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    other_workspace: bool = False,
) -> None:
    """Before the skills of a project join another project, by a merge or a move: what they
    publish is suspended. Its approval was given by an admin here: it comes back only once
    an admin of the project it joins approves it again. The decision stays in the history.

    Moving to ``other_workspace``, what clients reported stays behind: who uses a skill,
    from which installation and when is known to the workspace they reported it in.
    """
    if other_workspace:
        await session.execute(
            delete(SkillUsage).where(
                SkillUsage.skill_id.in_(select(Skill.id).where(Skill.project_id == project_id))
            )
        )
    latest = (
        select(SkillVersion.id)
        .join(Skill, Skill.id == SkillVersion.skill_id)
        .where(Skill.project_id == project_id, SkillVersion.state == SkillVersionState.APPROVED)
        .distinct(SkillVersion.skill_id)
        .order_by(SkillVersion.skill_id, SkillVersion.number.desc())
    )
    suspended = await session.execute(
        update(SkillVersion)
        .where(SkillVersion.id.in_(latest), SkillVersion.suspended_at.is_(None))
        .values(suspended_at=func.now(), suspended_by_id=actor_id)
        .returning(
            SkillVersion.skill_id,
            SkillVersion.id,
            SkillVersion.number,
            SkillVersion.revision,
            SkillVersion.content_hash,
        )
    )
    suspended_rows = suspended.all()
    await _compare_open_proposals_with_nothing(
        session, select(Skill.id).where(Skill.project_id == project_id)
    )
    for skill_id, version_id, number, revision, content_hash in suspended_rows:
        await events.emit(
            session,
            "skill.suspend",
            workspace_id=workspace_id,
            target_type="skill",
            target_id=skill_id,
            metadata={
                "version": number,
                "version_id": version_id,
                "revision": revision,
                "content_hash": content_hash,
                "reason": "project_moved",
            },
        )


# --- Review -------------------------------------------------------------------


async def _open_version(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID, *, lock: bool = False
) -> tuple[SkillAccess, SkillVersion]:
    found, version = await get_version(session, principal, version_id, Role.EDITOR, lock=lock)
    if version.state not in OPEN_STATES:
        raise _conflict("skill.not_open", "This version is not an open proposal")
    return found, version


async def mark_seen(
    session: AsyncSession,
    principal: Principal,
    version_id: uuid.UUID,
    path: str,
    sha256: str | None,
    seen: bool,
    *,
    old_sha256: str | None,
) -> tuple[SkillAccess, SkillVersion]:
    """Mark a changed file as seen by the caller, as it is now (or take the mark back).

    The mark names both sides of the change the caller was shown: once what it is compared
    with changes (a suspension compares it with nothing), a mark given on the earlier diff,
    arriving late, is refused. A full file was not seen from its diff.

    Only a person at a browser: a mark says that they read the file.
    """
    found, version = await _open_version(session, principal, version_id, lock=True)
    if not _at_browser(principal):
        raise ApiError(403, "auth.session_required", "This endpoint requires a browser session")
    change = next((c for c in await _changes(session, version) if c.path == path), None)
    if change is None:
        raise ApiError(404, "skill.file_not_found", "This version does not change that file")
    if seen and (change.sha256, change.old_sha256) != (sha256, old_sha256):
        raise _conflict(
            "skill.content_changed",
            "The file changed since you opened it",
            sha256=change.sha256,
            old_sha256=change.old_sha256,
        )
    where = (
        SkillReviewMark.version_id == version.id,
        SkillReviewMark.user_id == principal.user_id,
        SkillReviewMark.path == path,
    )
    await session.execute(delete(SkillReviewMark).where(*where))
    if seen:
        session.add(
            SkillReviewMark(
                version_id=version.id, user_id=principal.user_id, path=path, sha256=sha256
            )
        )
    await session.flush()
    return found, version


async def add_comment(
    session: AsyncSession,
    principal: Principal,
    version_id: uuid.UUID,
    path: str,
    line: int | None,
    body: str,
    revision: int,
) -> tuple[SkillAccess, SkillReviewComment]:
    """Comment on the revision the caller sees; a newer one is 409 ``skill.content_changed``."""
    found, version = await _open_version(session, principal, version_id, lock=True)
    if revision != version.revision:
        raise _conflict(
            "skill.content_changed",
            "The proposal changed since you opened it",
            revision=version.revision,
        )
    files = content.all_files(await version_snapshot(session, version))
    base = (
        await session.get(SkillVersion, version.base_version_id)
        if version.base_version_id
        else None
    )
    old = content.all_files(await version_snapshot(session, base)) if base else {}
    text = files.get(path, old.get(path))
    if text is None:
        raise ApiError(404, "skill.file_not_found", "This version has no such file")
    if line is not None and line > max(1, len(text.splitlines())):
        raise ApiError(
            422, "skill.line_out_of_range", "The file has no such line", params={"line": line}
        )
    comment = SkillReviewComment(
        version_id=version.id,
        revision=version.revision,
        path=path,
        line=line,
        body=body,
        author_id=principal.user_id,
    )
    session.add(comment)
    await session.flush()
    await events.emit(
        session,
        "skill.comment",
        workspace_id=found.skill.workspace_id,
        target_type="skill",
        target_id=found.skill.id,
        metadata={"version": version.number, "version_id": version.id, "comment_id": comment.id},
        payload={"body": body, "path": path, "line": line},
    )
    return found, comment


def _comment_not_found() -> ApiError:
    return ApiError(404, "skill.comment_not_found", "Comment not found")


async def delete_comment(
    session: AsyncSession, principal: Principal, comment_id: uuid.UUID
) -> None:
    """Delete a comment: only its author does, with access checked again under the locks."""
    version_id = await session.scalar(
        select(SkillReviewComment.version_id).where(SkillReviewComment.id == comment_id)
    )
    if version_id is None:
        raise _comment_not_found()
    try:
        found, _ = await get_version(session, principal, version_id, Role.EDITOR, lock=True)
    except ApiError as error:
        if error.status_code == 404:
            raise _comment_not_found() from error
        raise
    comment = await session.scalar(
        select(SkillReviewComment)
        .where(SkillReviewComment.id == comment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if comment is None:
        raise _comment_not_found()
    if comment.author_id != principal.user_id:
        raise ApiError(403, "skill.not_comment_author", "Only its author deletes a comment")
    await hold.ensure_not_held(session, found.skill.workspace_id)
    await session.delete(comment)
    await session.flush()


async def _comments(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID
) -> list[SkillCommentOut]:
    rows = list(
        await session.scalars(
            select(SkillReviewComment)
            .where(SkillReviewComment.version_id == version_id)
            .order_by(SkillReviewComment.created_at, SkillReviewComment.id)
        )
    )
    people = await _people(session, principal, [row.author_id for row in rows])
    return [
        SkillCommentOut(
            id=row.id,
            version_id=row.version_id,
            revision=row.revision,
            path=row.path,
            line=row.line,
            body=row.body,
            author=_person(people, row.author_id),
            created_at=row.created_at,
        )
        for row in rows
    ]


async def review(session: AsyncSession, found: SkillAccess, version: SkillVersion) -> SkillReview:
    """A proposal as its reviewer sees it: changed files scripts first, with their diff,
    what each script seems to touch and whether the caller saw it, the comments, and
    whether the caller can approve it now."""
    found = await _hold(session, found)
    versions = await _versions(session, found.skill.id)
    version = next(v for v in versions if v.id == version.id)
    numbers = {v.id: v.number for v in versions}
    current = await _published(session, found.skill, versions)
    published = current.id if current else None
    base = next((v for v in versions if v.id == version.base_version_id), None)
    old = content.all_files(await version_snapshot(session, base)) if base else {}
    new = content.all_files(await version_snapshot(session, version))
    changes = content.compare(old, new)
    changed = [change for change in changes if change.status != "unchanged"]
    marks = await _marks(session, version.id, found.principal.user_id)
    unseen = _unseen(changed, marks)
    eligible = await eligible_reviewers(session, found.skill)
    people = await _people(session, found.principal, [*_version_people(version), *eligible])
    blockers = _blockers(found, version)
    return SkillReview(
        version=_summary(version, numbers, people, published),
        skill_id=found.skill.id,
        name=version.name,
        base_name=base.name if base else None,
        files=[
            SkillReviewFile(
                path=change.path,
                status=change.status,  # type: ignore[arg-type]
                sha256=change.sha256,
                old_sha256=change.old_sha256,
                script=change.script,
                added=change.added,
                removed=change.removed,
                diff=change.diff,
                binary=change.binary,
                mime_type=change.mime_type,
                size=change.size,
                old_size=change.old_size,
                image=change.image,
                old_image=change.old_image,
                hints=_hints(change, new.get(change.path)),
                seen=change.path not in unseen,
            )
            for change in changed
        ],
        unchanged=[change.path for change in changes if change.status == "unchanged"],
        comments=await _comments(session, found.principal, version.id),
        can_approve=not blockers,
        blockers=blockers,
        unseen=unseen,
        is_author=found.principal.user_id in version.author_ids,
        eligible_reviewers=[
            SkillPerson(user_id=user_id, name=people.get(user_id)) for user_id in eligible
        ],
    )


# --- Trash --------------------------------------------------------------------


async def trash_skill(session: AsyncSession, found: SkillAccess) -> None:
    """Move a skill to the trash: clients lose it at the next sync, like a suspension."""
    found = await get_skill(
        session, found.principal, found.skill.id, Role.EDITOR, in_trash=False, lock=True
    )
    found.skill.trashed_at = _now()
    await session.flush()
    await events.emit(
        session,
        "skill.trash",
        workspace_id=found.skill.workspace_id,
        target_type="skill",
        target_id=found.skill.id,
    )


async def restore_skill(session: AsyncSession, found: SkillAccess) -> None:
    """Take a skill out of the trash. Its last approved version is served again: it was
    approved and taking it to the trash changed nothing in it."""
    found = await _relock(
        session, found.principal, found.skill.id, Role.EDITOR, in_trash=True, write_project=True
    )
    await _ensure_room(session, found.skill.project_id)
    found.skill.trashed_at = None
    await session.flush()
    await events.emit(
        session,
        "skill.restore",
        workspace_id=found.skill.workspace_id,
        target_type="skill",
        target_id=found.skill.id,
    )


async def list_trash(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> list[SkillTrashed]:
    rows = await session.execute(
        visible_skills(principal, project_id=project_id)
        .where(Skill.trashed_at.is_not(None))
        .order_by(Skill.trashed_at.desc(), Skill.id)
    )
    return [
        SkillTrashed(
            id=skill.id,
            project_id=skill.project_id,
            name=skill.name,
            slug=skill.slug,
            level_rank=skill.level_rank,
            trashed_at=skill.trashed_at,
            purge_at=skill.trashed_at + TRASH_RETENTION,
        )
        for skill in (row.Skill for row in rows)
        if skill.trashed_at is not None
    ]


async def _record_purge(
    session: AsyncSession, workspace_id: uuid.UUID, skill_id: uuid.UUID, reason: str
) -> None:
    await events.emit(
        session,
        "skill.purge",
        workspace_id=workspace_id,
        target_type="skill",
        target_id=skill_id,
        metadata={"reason": reason},
    )


async def purge_skill(session: AsyncSession, found: SkillAccess) -> None:
    """Delete a trashed skill for good, with its versions, reviews and usage."""
    found = await get_skill(
        session, found.principal, found.skill.id, Role.ADMIN, in_trash=True, lock=True
    )
    await hold.ensure_not_held(session, found.skill.workspace_id)
    await session.execute(delete(Skill).where(Skill.id == found.skill.id))
    await _record_purge(session, found.skill.workspace_id, found.skill.id, "manual")


async def purge_expired_trash(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete the skills trashed more than ``TRASH_RETENTION`` ago. For a scheduler.

    Their projects are held first, in order, as every change of a project and its skills
    does: deleting a skill keeps who could read it, which refers to its project, and a
    change of the project waiting for the skill would otherwise wait for each other.
    """
    cutoff = (now or _now()) - TRASH_RETENTION
    expired = (
        Skill.trashed_at < cutoff,
        permissions.active_project(Skill.project_id),
        hold.not_held(Skill.workspace_id),
    )
    projects = await _lock_projects(
        session, set(await session.scalars(select(Skill.project_id).where(*expired).distinct()))
    )
    if not projects:
        return 0
    rows = (
        await session.execute(
            delete(Skill)
            .where(*expired, Skill.project_id.in_(projects))
            .returning(Skill.id, Skill.workspace_id)
        )
    ).all()
    for row in rows:
        await _record_purge(session, row.workspace_id, row.id, "expired")
    return len(rows)


# --- Duplicates ---------------------------------------------------------------


async def _effective_change(
    session: AsyncSession,
    skill: Skill,
    target_id: uuid.UUID,
    level_rank: int,
    change: ContentMoveChange,
) -> ContentMoveChange:
    """With content policies of extensions, who reads a skill is not only a matter of roles
    and clearances: who would read the copy and does not read the skill now is counted under
    the policies, for each member of the target project."""
    if not registry.scope_policies:
        return change
    overview = permissions.workspace_access_overview(skill.workspace_id).subquery()
    members = (
        await session.execute(
            select(overview.c.user_id, overview.c.role, overview.c.clearance_rank).where(
                overview.c.project_id == target_id
            )
        )
    ).all()
    ids = [member.user_id for member in members]
    # Each member as they read with two-step verification: a workspace that requires it
    # still lets them read once verified.
    after = await permissions.readers_of(
        session, skill.workspace_id, target_id, level_rank, ids, two_step_verified=True
    )
    before = await permissions.readers_of(
        session, skill.workspace_id, skill.project_id, skill.level_rank, ids, two_step_verified=True
    )
    gained = Counter(
        (member.role, member.clearance_rank)
        for member in members
        if member.user_id in after - before
    )
    return change.model_copy(
        update={
            "gained_total": sum(gained.values()),
            "gained_access": [
                AudienceGain(role=role, clearance_rank=clearance, count=count)
                for (role, clearance), count in sorted(gained.items())
            ],
            "widening": change.widening or bool(gained),
        }
    )


async def duplicate(
    session: AsyncSession,
    found: SkillAccess,
    *,
    project_id: uuid.UUID,
    slug: str | None,
    dry_run: bool,
    confirm_widening: bool,
) -> tuple[Skill | None, ContentMoveChange]:
    """Copy the draft of a skill into a project of the same workspace, as a new draft.

    The copy is independent and is approved there. Its level is the skill's, raised to
    the default level of the target project when that is higher; when the copy lets
    more people read the skill, it is previewed and confirmed at a browser.
    """
    principal = found.principal
    # Both projects, then the skill, then the caller's membership, and access checked again:
    # a move of the skill or a change of the caller's access waits for the copy.
    found = await _relock(
        session,
        principal,
        found.skill.id,
        Role.EDITOR,
        in_trash=False,
        projects=[project_id],
        write_project=True,
    )
    skill = found.skill
    target_access, project = await _project_access(session, principal, project_id)
    if target_access.workspace_id != skill.workspace_id:
        raise ApiError(
            422, "skill.other_workspace", "A skill is duplicated within its own workspace"
        )
    level_rank = max(skill.level_rank, project.default_level_rank)
    permissions.ensure_can_assign_level(target_access, level_rank)
    change = await move_change(
        session, skill.workspace_id, skill.project_id, project_id, [level_rank], 1
    )
    change = await _effective_change(session, skill, project_id, level_rank, change)
    if dry_run:
        return None, change
    ensure_widening_confirmed(
        principal, change, confirm_widening, "skill.widening_confirmation_required"
    )
    source = await draft_snapshot(session, skill)
    snapshot = Snapshot(
        await _agent_name(session, principal, target_access, slug, content.slugify(skill.slug)),
        source.name,
        source.description,
        source.body,
        source.files,
    )
    # Whoever wrote the original does not approve the copy either.
    # Who wrote what the draft holds: the approved versions and the open proposal.
    authors = [
        author
        for version in await _versions(session, skill.id)
        if version.state is SkillVersionState.APPROVED
        or (version.state in OPEN_STATES and version.rollback_of_id is None)
        for author in version.author_ids
    ]
    editors = list(dict.fromkeys([*authors, *skill.draft_editor_ids, principal.user_id]))
    copy = await _new_skill(
        session, target_access, project, snapshot, level_rank, skill.id, editors
    )
    await _ensure_readable(session, principal, copy)
    await events.emit(
        session,
        "skill.duplicate",
        workspace_id=copy.workspace_id,
        target_type="skill",
        target_id=copy.id,
        metadata={
            "project_id": copy.project_id,
            "level_rank": level_rank,
        },
        payload={"name": copy.name, "slug": copy.slug},
    )
    return copy, change


# --- Usage ----------------------------------------------------------------------


async def report_usage(
    session: AsyncSession,
    found: SkillAccess,
    *,
    client: SkillClient,
    installation_id: str,
    content_hash: str,
) -> None:
    """Record which content of the skill a client of the caller has now.

    The skill is held and access checked again first: a report that waited for a move to
    another workspace, which leaves usage behind, does not follow it there unless the
    caller reads it there too.
    """
    found = await _relock(session, found.principal, found.skill.id, Role.VIEWER, in_trash=None)
    version_id = await session.scalar(
        select(SkillVersion.id)
        .where(
            SkillVersion.skill_id == found.skill.id,
            SkillVersion.state == SkillVersionState.APPROVED,
            SkillVersion.approved_hash == content_hash,
        )
        .order_by(SkillVersion.number.desc())
        .limit(1)
    )
    await upsert_usage(session, found, client, installation_id, version_id, content_hash)


async def upsert_usage(
    session: AsyncSession,
    found: SkillAccess,
    client: SkillClient,
    installation_id: str,
    version_id: uuid.UUID | None,
    content_hash: str,
) -> None:
    """Record a client version with the skill already locked and access checked."""
    values = {
        "skill_id": found.skill.id,
        "user_id": found.principal.user_id,
        "client": client,
        "installation_id": installation_id,
        "version_id": version_id,
        "content_hash": content_hash,
        "reported_at": func.now(),
    }
    await session.execute(
        insert(SkillUsage)
        .values(**values)
        .on_conflict_do_update(
            constraint="uq_skill_usage_skill_id_user_id_client_installation_id",
            set_={
                "version_id": version_id,
                "content_hash": content_hash,
                "reported_at": func.now(),
            },
        )
    )


async def usage(session: AsyncSession, found: SkillAccess) -> SkillUsageOut:
    """Who has which version: everybody for the admins, only themselves for the others."""
    found = await _hold(session, found)
    versions = await _versions(session, found.skill.id)
    numbers = {version.id: version.number for version in versions}
    current = await _published(session, found.skill, versions)
    published = current.number if current else None
    stmt = select(SkillUsage).where(SkillUsage.skill_id == found.skill.id)
    if not found.access.role.at_least(Role.ADMIN):
        stmt = stmt.where(SkillUsage.user_id == found.principal.user_id)
    rows = list(await session.scalars(stmt.order_by(SkillUsage.reported_at.desc())))
    people = await _people(session, found.principal, [row.user_id for row in rows])
    entries = []
    for row in rows:
        number = numbers.get(row.version_id) if row.version_id else None
        entries.append(
            SkillUsageEntry(
                user=SkillPerson(user_id=row.user_id, name=people.get(row.user_id)),
                client=row.client,
                installation_id=row.installation_id,
                version_number=number,
                reported_at=row.reported_at,
                # The bytes count, not the number: a rollback publishes content clients may have.
                behind=(
                    row.content_hash != current.approved_hash
                    if current is not None
                    else number is not None
                ),
            )
        )
    return SkillUsageOut(published_number=published, entries=entries)


# --- Activity -------------------------------------------------------------------


async def activity(session: AsyncSession, found: SkillAccess) -> list[SkillActivity]:
    """What happened to the skill, newest first, from the audit log."""
    found = await _hold(session, found)
    rows = (
        await session.execute(
            select(AuditEvent, User.name)
            .outerjoin(User, User.id == AuditEvent.actor_user_id)
            .where(
                AuditEvent.workspace_id == found.skill.workspace_id,
                AuditEvent.target_type == "skill",
                AuditEvent.target_id == str(found.skill.id),
            )
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(200)
        )
    ).all()
    unknown = await known_people.unknown(
        session, found.principal, [event.actor_user_id for event, _ in rows]
    )
    return [
        SkillActivity(
            id=event.id,
            occurred_at=event.created_at,
            action=event.action,
            actor=(
                SkillPerson(
                    user_id=event.actor_user_id,
                    name=None if event.actor_user_id in unknown else name,
                )
                if event.actor_user_id is not None
                else None
            ),
            metadata=event.details,
        )
        for event, name in rows
    ]


async def _audited_skill(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    include_deleted: bool = False,
) -> ColumnElement[bool]:
    """The events of a skill the reader can read now, or, once purged, could have read as it
    last was (its project and level are kept as it goes). A skill moved to another workspace
    leaves its events here hidden: who reads it there is not who read it here."""
    visible = (
        visible_skills(principal)
        .where(Skill.workspace_id == workspace_id)
        .with_only_columns(cast(Skill.id, Text))
    )
    if not include_deleted:
        return AuditEvent.target_id.in_(visible)
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    purged = (
        select(cast(PurgedTarget.id, Text))
        .join(
            scope,
            permissions.content_visible(
                principal, scope, PurgedTarget.project_id, PurgedTarget.level_rank
            ),
        )
        .where(PurgedTarget.id.not_in(select(Skill.id)))
    )
    return AuditEvent.target_id.in_(visible.union(purged))


audit.restrict_to_readers("skill", _audited_skill)
