"""Skills: drafts, proposals and their review, versions, suspension, trash, duplicates, usage."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import Principal, PrincipalDep, SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import declares, responses
from syna.permissions import ProjectAccess, require_project_role
from syna.skills import distribution, importing, service
from syna.skills.schemas import (
    SearchText,
    SkillActivity,
    SkillCommentIn,
    SkillCommentOut,
    SkillCreate,
    SkillDecision,
    SkillDiff,
    SkillDraftRevisionOut,
    SkillDraftRevisionSummary,
    SkillDraftUpdate,
    SkillDuplicate,
    SkillDuplicated,
    SkillImported,
    SkillOut,
    SkillPropose,
    SkillReview,
    SkillRollback,
    SkillSeen,
    SkillSummary,
    SkillTrashed,
    SkillUsageOut,
    SkillUsageReport,
    SkillVersionOut,
    SkillVersionSummary,
)
from syna.skills.service import SkillAccess
from syna.workspaces.models import Role

router = APIRouter(tags=["skills"])


def _skill(
    minimum: Role = Role.VIEWER, *, in_trash: bool | None = None
) -> Callable[..., Awaitable[SkillAccess]]:
    """Dependency for routes with a ``skill_id`` path parameter."""

    @declares(403, 404, writes=(409,))
    async def dependency(
        skill_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> SkillAccess:
        return await service.get_skill(session, principal, skill_id, minimum, in_trash=in_trash)

    return dependency


AsProjectMember = Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))]
AsProjectEditor = Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))]
Readable = Annotated[SkillAccess, Depends(_skill())]
Editable = Annotated[SkillAccess, Depends(_skill(Role.EDITOR, in_trash=False))]
Administrable = Annotated[SkillAccess, Depends(_skill(Role.ADMIN, in_trash=False))]
Trashed = Annotated[SkillAccess, Depends(_skill(Role.EDITOR, in_trash=True))]
Purgeable = Annotated[SkillAccess, Depends(_skill(Role.ADMIN, in_trash=True))]


async def _out(session: AsyncSession, principal: Principal, skill_id: uuid.UUID) -> SkillOut:
    """The skill as the API returns it, read again so that it reflects the last change."""
    return await service.skill_out(session, await service.get_skill(session, principal, skill_id))


async def _version(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID
) -> SkillVersionOut:
    found, version = await service.get_version(session, principal, version_id)
    return await service.version_out(session, found, version)


# --- Skills -----------------------------------------------------------------


@router.get("/projects/{project_id}/skills")
async def list_skills(
    access: AsProjectMember,
    principal: PrincipalDep,
    session: SessionDep,
    q: Annotated[SearchText | None, Query()] = None,
) -> list[SkillSummary]:
    """The skills of the project the caller can read, by name.

    ``q`` searches their name, description and instructions.
    """
    return await service.list_skills(session, principal, access.project_id, q)


@router.post(
    "/projects/{project_id}/skills",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 413, 422),
)
async def create_skill(
    payload: SkillCreate, access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> SkillOut:
    """Create a skill with its draft. Clients receive nothing until a version is approved.

    Limits: 100 skills per project (409 ``skill.limit_reached``), 100 KB per text file,
    512 KB per image and 2 MB per skill (413 ``skill.file_too_large``, ``skill.too_large``),
    text or png, jpg, gif and webp images as data URIs checked by their bytes (422
    ``skill.image_invalid``), no archives or other binaries (422
    ``skill.file_type_not_allowed``). The agent name is unique
    in the project (409 ``skill.slug_taken``).
    """
    skill = await service.create_skill(session, principal, access, payload)
    await session.commit()
    return await _out(session, principal, skill.id)


ArchiveUpload = Annotated[
    UploadFile,
    File(
        description="A zip in the Agent Skills format: SKILL.md with `name` and `description` "
        "front matter, at the root or in one folder, and the files beside it. At most 4 MB."
    ),
]


async def _archive(upload: UploadFile) -> bytes:
    """The bytes of the archive, never more than one past the limit: the import says so."""
    try:
        return await upload.read(importing.MAX_ARCHIVE_BYTES + 1)
    finally:
        await upload.close()


@router.post(
    "/projects/{project_id}/skills/import",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 413, 422),
)
async def import_skill(
    file: ArchiveUpload, access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> SkillImported:
    """Create a skill from a zip, as a draft that goes through the usual review. Its agent
    name is the `name` of the front matter for whoever may choose one (as on create).

    A zip that breaks a rule is 422 ``skill.import_invalid`` with every problem in
    ``params.errors`` (``code``, ``detail``, ``path``): the limits of the editor (100 KB per
    text file, 512 KB per png, jpg, gif or webp image checked by its bytes, 2 MB per skill, no
    other binary), paths that stay inside the skill (no absolute path,
    ``..``, backslash, link, or two paths equal but for case), and the archive itself (at most
    4 MB and 512 entries, sizes as declared, no encryption, stored or deflated).
    ``__pycache__`` folders, ``.pyc`` and ``.pyo`` files and ``.DS_Store`` are left out and
    listed in ``skipped``.
    """
    skill, skipped = await service.import_skill(session, principal, access, await _archive(file))
    await session.commit()
    out = await _out(session, principal, skill.id)
    return SkillImported(**out.model_dump(), skipped=skipped)


@router.get("/projects/{project_id}/skill-trash")
async def list_skill_trash(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep
) -> list[SkillTrashed]:
    """Trashed skills the caller can read, newest first."""
    return await service.list_trash(session, principal, access.project_id)


@router.get("/skills/{skill_id}")
async def get_skill(found: Readable, principal: PrincipalDep, session: SessionDep) -> SkillOut:
    """The skill with its draft, what a proposal of it would check, and how it differs
    from the last approved version. 404 ``skill.not_found`` for whoever cannot read it."""
    return await service.skill_out(session, found)


@router.patch("/skills/{skill_id}", responses=responses(409, 413, 422))
async def update_skill_draft(
    payload: SkillDraftUpdate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> SkillOut:
    """Save the draft (autosave). Clients keep receiving the approved version."""
    await service.update_draft(session, found, payload)
    await session.commit()
    return await _out(session, principal, found.skill.id)


@router.post("/skills/{skill_id}/import", responses=responses(409, 413, 422))
async def import_skill_draft(
    file: ArchiveUpload,
    found: Editable,
    principal: PrincipalDep,
    session: SessionDep,
    expected_revision: Annotated[
        int | None,
        Form(description="The `draft_revision` the import replaces, as for a save."),
    ] = None,
) -> SkillImported:
    """Replace the draft with a zip, as a new draft version to propose: its description,
    instructions and every file; files the zip lacks leave the draft. The skill keeps its
    name and agent name. Errors as for ``import_skill``; 409 ``skill.draft_conflict`` when
    the draft was saved since ``expected_revision``."""
    skipped = await service.import_draft(session, found, await _archive(file), expected_revision)
    await session.commit()
    out = await _out(session, principal, found.skill.id)
    return SkillImported(**out.model_dump(), skipped=skipped)


@router.get("/skills/{skill_id}/draft-revisions")
async def list_skill_draft_revisions(
    found: Readable, session: SessionDep
) -> list[SkillDraftRevisionSummary]:
    """Every save of the draft, newest first: who saved it and when."""
    return await service.list_draft_revisions(session, found)


@router.get("/skills/{skill_id}/draft-revisions/{revision}", responses=responses(404))
async def get_skill_draft_revision(
    revision: int, found: Readable, session: SessionDep
) -> SkillDraftRevisionOut:
    """The draft as a save left it, its files included, to read back what was overwritten.
    404 ``skill.draft_revision_not_found``."""
    return await service.draft_revision_out(session, found, revision)


@router.post("/skills/{skill_id}/propose", responses=responses(403, 409, 422))
async def propose_skill_version(
    payload: SkillPropose, found: Editable, principal: PrincipalDep, session: SessionDep
) -> SkillVersionOut:
    """Propose the draft for approval, or revise the open proposal with it.

    A validation error is 422 ``skill.invalid`` with ``params.issues``. Any admin of the
    project other than its authors can then approve it. At a browser only (403
    ``auth.session_required``): an agent writes drafts, a person proposes them.
    """
    version = await service.propose(
        session,
        found,
        expected_revision=payload.expected_revision,
        note=payload.note,
        reviewer_id=payload.reviewer_id,
    )
    await session.commit()
    return await _version(session, principal, version.id)


@router.post("/skills/{skill_id}/rollback", responses=responses(403, 404, 409, 422))
async def rollback_skill(
    payload: SkillRollback, found: Editable, principal: PrincipalDep, session: SessionDep
) -> SkillVersionOut:
    """Propose an approved version again, as a new version: a second admin approves it. At a
    browser only (403 ``auth.session_required``)."""
    version = await service.rollback(
        session,
        found,
        version_id=payload.version_id,
        note=payload.note,
        reviewer_id=payload.reviewer_id,
    )
    await session.commit()
    return await _version(session, principal, version.id)


@router.post("/skills/{skill_id}/suspend", responses=responses(409))
async def suspend_skill(
    found: Administrable, principal: PrincipalDep, session: SessionDep
) -> SkillOut:
    """Take the published version away from every client at their next sync, without an
    approval. Publishing again goes through an approval (a rollback or a new version)."""
    await service.suspend(session, found)
    await session.commit()
    return await _out(session, principal, found.skill.id)


@router.post("/skills/{skill_id}/trash")
async def trash_skill(found: Editable, principal: PrincipalDep, session: SessionDep) -> SkillOut:
    await service.trash_skill(session, found)
    await session.commit()
    return await _out(session, principal, found.skill.id)


@router.post("/skills/{skill_id}/restore", responses=responses(409))
async def restore_skill(found: Trashed, principal: PrincipalDep, session: SessionDep) -> SkillOut:
    await service.restore_skill(session, found)
    await session.commit()
    return await _out(session, principal, found.skill.id)


@router.post("/skills/{skill_id}/purge", status_code=status.HTTP_204_NO_CONTENT)
async def purge_skill(found: Purgeable, session: SessionDep) -> Response:
    """Delete a trashed skill for good, with its versions and their review."""
    await service.purge_skill(session, found)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/skills/{skill_id}/duplicate", responses=responses(403, 404, 409, 422))
async def duplicate_skill(
    payload: SkillDuplicate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> SkillDuplicated:
    """Copy the draft into another project of the workspace, as an independent draft
    approved there. When more people would read it, preview with ``dry_run`` and
    confirm with ``confirm_widening`` at a browser (409
    ``skill.widening_confirmation_required`` with ``params.move_change``)."""
    copy, change = await service.duplicate(
        session,
        found,
        project_id=payload.project_id,
        slug=payload.slug,
        dry_run=payload.dry_run,
        confirm_widening=payload.confirm_widening,
    )
    if copy is None:
        return SkillDuplicated(skill=None, move_change=change)
    await session.commit()
    return SkillDuplicated(skill=await _out(session, principal, copy.id), move_change=change)


# --- Versions -----------------------------------------------------------------


@router.get("/skills/{skill_id}/versions")
async def list_skill_versions(found: Readable, session: SessionDep) -> list[SkillVersionSummary]:
    """Every version, newest first: who proposed and decided it, its hash, its state."""
    return await service.list_versions(session, found)


@router.get("/skills/{skill_id}/diff", responses=responses(404))
async def diff_skill(
    found: Readable,
    session: SessionDep,
    from_version: Annotated[
        uuid.UUID | None, Query(description="Omit to compare with nothing.")
    ] = None,
    to_version: Annotated[uuid.UUID | None, Query(description="Omit for the draft.")] = None,
) -> SkillDiff:
    """Two versions compared, or a version with the draft, file by file, scripts first."""
    return await service.diff(session, found, from_version, to_version)


@router.get("/skill-versions/{version_id}", responses=responses(404))
async def get_skill_version(
    version_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    revision: Annotated[
        int | None, Query(ge=1, description="An earlier revision of a proposal.")
    ] = None,
) -> SkillVersionOut:
    """A version with its content; earlier revisions of a proposal stay readable."""
    found, version = await service.get_version(session, principal, version_id)
    return await service.version_out(session, found, version, revision)


@router.get(
    "/skill-versions/{version_id}/download",
    response_class=Response,
    responses={
        **responses(404),
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}},
    },
)
async def download_skill_version(
    version_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> Response:
    """Download an approved Agent Skill and record the version for this user."""
    slug, number, archive = await distribution.download_version(session, principal, version_id)
    await session.commit()
    return Response(
        archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{slug}-v{number}.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/skill-versions/{version_id}/review", responses=responses(404))
async def get_skill_review(
    version_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SkillReview:
    """The proposal as its reviewer sees it, with whether the caller can approve it now."""
    found, version = await service.get_version(session, principal, version_id)
    return await service.review(session, found, version)


@router.put("/skill-versions/{version_id}/seen", responses=responses(403, 404, 409))
async def mark_skill_file_seen(
    payload: SkillSeen, version_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SkillReview:
    """Mark a changed file as seen, for the content it has now (``sha256``) and the content
    it is compared with (``old_sha256``), or unmark it. A later revision that changes the file
    voids the mark. At a browser only (403 ``auth.session_required``): a mark counts toward
    an approval."""
    found, version = await service.mark_seen(
        session,
        principal,
        version_id,
        payload.path,
        payload.sha256,
        payload.seen,
        old_sha256=payload.old_sha256,
    )
    await session.commit()
    found, version = await service.get_version(session, principal, version_id)
    return await service.review(session, found, version)


@router.post(
    "/skill-versions/{version_id}/comments",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 422),
)
async def add_skill_comment(
    payload: SkillCommentIn, version_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SkillCommentOut:
    """Comment on a line of a file of an open proposal, or on the whole file."""
    _found, comment = await service.add_comment(
        session, principal, version_id, payload.path, payload.line, payload.body, payload.revision
    )
    await session.commit()
    found, version = await service.get_version(session, principal, version_id)
    review = await service.review(session, found, version)
    return next(item for item in review.comments if item.id == comment.id)


@router.delete(
    "/skill-comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 409),
)
async def delete_skill_comment(
    comment_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> Response:
    await service.delete_comment(session, principal, comment_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/skill-versions/{version_id}/approve", responses=responses(403, 404, 409))
async def approve_skill_version(
    payload: SkillDecision, version_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SkillVersionOut:
    """Approve a proposal: clients receive it from their next sync.

    Only an admin of the project who did not write it, at a browser (403
    ``skill.author_cannot_approve``, ``auth.session_required``), for the exact
    ``content_hash`` shown (409 ``skill.content_changed``) and once every changed file
    is marked as seen (409 ``skill.unseen_files`` with ``params.paths``).
    """
    await service.approve(session, principal, version_id, payload.content_hash, payload.note)
    await session.commit()
    return await _version(session, principal, version_id)


@router.post("/skill-versions/{version_id}/request-changes", responses=responses(403, 404, 409))
async def request_skill_changes(
    payload: SkillDecision, version_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SkillVersionOut:
    """Send a proposal back to its authors with a note; they revise it from the draft."""
    await service.request_changes(
        session, principal, version_id, payload.content_hash, payload.note
    )
    await session.commit()
    return await _version(session, principal, version_id)


@router.post("/skill-versions/{version_id}/withdraw", responses=responses(403, 404, 409))
async def withdraw_skill_version(
    version_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SkillVersionOut:
    """Withdraw an open proposal: its authors or an admin."""
    await service.withdraw(session, principal, version_id)
    await session.commit()
    return await _version(session, principal, version_id)


# --- Usage and activity -------------------------------------------------------


@router.post("/skills/{skill_id}/usage", status_code=status.HTTP_204_NO_CONTENT)
async def report_skill_usage(
    payload: SkillUsageReport, found: Readable, session: SessionDep
) -> Response:
    """A client of the caller reports the content of the skill it has now."""
    await service.report_usage(
        session,
        found,
        client=payload.client,
        installation_id=payload.installation_id,
        content_hash=payload.content_hash,
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/skills/{skill_id}/usage")
async def get_skill_usage(found: Readable, session: SessionDep) -> SkillUsageOut:
    """Who has which version, and who is behind. Admins see everybody, others themselves."""
    return await service.usage(session, found)


@router.get("/skills/{skill_id}/activity")
async def list_skill_activity(found: Readable, session: SessionDep) -> list[SkillActivity]:
    """What happened to the skill, newest first: proposals, decisions, suspensions, trash."""
    return await service.activity(session, found)
