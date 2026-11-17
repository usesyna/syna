"""Creating and removing the sample workspace.

Creation has two halves. :func:`start_sample_workspace` creates the empty
workspace, marked as a sample and ``creating``; :func:`fill_sample_workspace`
runs the contributions, which takes a few seconds: the worker does it for a
sample created from the web app (``sample.fill``), and
:func:`create_sample_workspace` does both inline (command line, tests).

Unlike most services, filling commits: the connections of the sample run
their imports in transactions of their own, as the worker would, and each
contribution is committed after it runs, with the progress.
"""

import logging
import uuid
from collections.abc import Mapping
from datetime import timedelta

from fastapi import status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs
from syna.ask import conversations as ask_conversations
from syna.auth.models import User, UserKind
from syna.errors import ApiError, raise_on_unique
from syna.exports import service as exports
from syna.exports.models import Export
from syna.messaging.integration_models import Bot
from syna.sample import content, documents, memory, people
from syna.sample.content import OWNER, SampleContext
from syna.sample.contributions import CONTRIBUTIONS
from syna.sample.models import SampleOrigin, SampleState, SampleWorkspace
from syna.storage.backend import get_storage
from syna.storage.models import Attachment
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, Workspace, WorkspaceKind, WorkspaceMember

logger = logging.getLogger("syna.sample")

FILL_TASK = "sample.fill"
# A sample still being created after this long lost its job: it is marked failed.
STALLED_AFTER = timedelta(minutes=15)
# The SQLSTATE of a transaction ended to settle a deadlock.
DEADLOCK = "40P01"


def _already_exists() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "sample.already_exists",
        "You already have a sample workspace: remove it before creating another one",
    )


async def find_sample(session: AsyncSession, user_id: uuid.UUID) -> SampleWorkspace | None:
    """The sample workspace a person created, if it still exists."""
    return await session.scalar(
        select(SampleWorkspace).where(SampleWorkspace.created_by_id == user_id)
    )


async def start_sample_workspace(
    session: AsyncSession,
    owner: User,
    *,
    language: str = "en",
    origin: SampleOrigin = SampleOrigin.ONBOARDING,
) -> SampleWorkspace:
    """Create the empty sample workspace of ``owner``, still to be filled. The caller commits.

    One sample workspace per person: a second one is a conflict.
    """
    data = content.load(language)
    if await find_sample(session, owner.id) is not None:
        raise _already_exists()
    workspace = await workspaces.create_workspace(
        session, name=data["workspace"]["name"], kind=WorkspaceKind.COMPANY, owner_id=owner.id
    )
    workspace.is_sample = True
    sample = SampleWorkspace(
        workspace_id=workspace.id,
        created_by_id=owner.id,
        origin=origin,
        language=language,
        state=SampleState.CREATING,
        steps_done=0,
        steps_total=len(CONTRIBUTIONS),
    )
    session.add(sample)
    with raise_on_unique({"uq_sample_workspaces_created_by_id": _already_exists}):
        await session.flush()
    await events.emit(
        session,
        "sample_workspace.create",
        workspace_id=workspace.id,
        actor_user_id=owner.id,
        target_type="workspace",
        target_id=workspace.id,
        metadata={"language": language, "origin": origin},
    )
    return sample


async def enqueue_fill(session: AsyncSession, sample: SampleWorkspace) -> None:
    await jobs.enqueue(
        session,
        FILL_TASK,
        workspace_id=sample.workspace_id,
        idempotency_key=f"sample-fill:{sample.workspace_id}",
    )


async def fill_sample_workspace(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    members: Mapping[str, uuid.UUID] | None = None,
) -> bool:
    """Add the content to a sample workspace that is being created; commits as it goes.

    ``members`` maps personas of the data (``writer``, ``reader``,
    ``support``) to accounts that join with the role and clearance of the
    persona and author its part of the content; the owner plays the others.
    Without ``members`` the personas join as fictional accounts that nobody can
    sign in to (``syna.sample.people``).
    Returns False when there is nothing to do (removed, or already filled).
    A failure marks the sample ``failed`` and is raised; a workspace removed
    while it was being filled simply stops it.
    """
    sample = await session.scalar(
        select(SampleWorkspace).where(SampleWorkspace.workspace_id == workspace_id)
    )
    if sample is None or sample.state is not SampleState.CREATING or sample.steps_done:
        return False
    data = content.load(sample.language)
    if members is None:
        # Asked for from the web app: its people are members without credentials.
        names = {persona: person["name"] for persona, person in data["workspace"]["people"].items()}
        members = await people.add_people(session, workspace_id, names, sample.language)
    context = SampleContext(
        session=session,
        workspace=await session.get_one(Workspace, workspace_id),
        language=sample.language,
        data=data,
        people={**members, OWNER: sample.created_by_id},
        # Whoever played a persona is recorded, so that a top-up never brings back a person
        # who was removed from the workspace since.
        parts={f"person:{persona}": str(user_id) for persona, user_id in members.items()},
    )
    progress = update(SampleWorkspace).where(SampleWorkspace.workspace_id == workspace_id)
    try:
        for done, contribution in enumerate(CONTRIBUTIONS, start=1):
            await contribution(context)
            await session.execute(progress.values(steps_done=done, parts=context.parts))
            await session.commit()
        await session.execute(progress.values(state=SampleState.READY))
        await session.commit()
    except Exception:
        await session.rollback()
        failed = await session.execute(progress.values(state=SampleState.FAILED))
        await session.commit()
        if failed.rowcount == 0:
            return False  # Removed meanwhile: nothing went wrong.
        raise
    return True


async def create_sample_workspace(
    session: AsyncSession,
    owner: User,
    *,
    language: str = "en",
    members: Mapping[str, uuid.UUID] | None = None,
    origin: SampleOrigin = SampleOrigin.ONBOARDING,
) -> Workspace:
    """Create and fill the sample company inline, owned by ``owner``; commits as it goes.

    When filling fails, the workspace is removed again and the error raised.
    """
    sample = await start_sample_workspace(session, owner, language=language, origin=origin)
    await session.commit()
    try:
        await fill_sample_workspace(session, sample.workspace_id, members=members)
    except BaseException:
        logger.exception("Could not create the sample workspace %s", sample.workspace_id)
        await remove_sample_workspace(session, sample.workspace_id)
        await session.commit()
        raise
    return await session.get_one(Workspace, sample.workspace_id)


async def fail_stalled(session: AsyncSession) -> int:
    """Mark failed the samples whose creation stopped without finishing. The caller commits."""
    stalled = await session.execute(
        update(SampleWorkspace)
        .where(
            SampleWorkspace.state == SampleState.CREATING,
            SampleWorkspace.created_at < func.now() - STALLED_AFTER,
        )
        .values(state=SampleState.FAILED)
    )
    return stalled.rowcount


async def remove_sample_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Delete a sample workspace with everything in it, files included. The caller commits.

    The jobs of a sample just created (indexing, embeddings, rule runs) may still be
    writing: when the database ends the removal to settle a deadlock with one of
    them, it is tried once more, in a savepoint so that nothing else of the caller's
    transaction is lost. The job it waited for has finished by then.

    Only a workspace created as a sample can be removed this way. Its content
    goes with it (the database cascades from its projects and from the
    workspace: pages with their databases, rows, views and templates, comment
    threads, public links, saved answers and the unanswered questions, rules
    with their runs and living blocks, tokens limited to it, conversations with
    their messages, members, audiences and stored events, bots with their
    accounts, webhooks, scheduled messages, custom emoji and notifications), the
    blobs of its files first: deleting a blob is idempotent, so a failure
    leaves a workspace that can be removed again. Saved answers asked elsewhere
    keep no excerpt or answer built on its items, as when an item is purged.
    """
    for attempt in (1, 2):
        try:
            async with session.begin_nested():
                await _remove(session, workspace_id)
            return
        except DBAPIError as error:
            if attempt == 2 or getattr(error.orig, "sqlstate", None) != DEADLOCK:
                raise
            logger.warning("Removing the sample workspace %s: deadlock, trying again", workspace_id)


async def _remove(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    workspace = await session.scalar(
        select(Workspace).where(Workspace.id == workspace_id).with_for_update()
    )
    if workspace is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "workspace.not_found", "Workspace not found")
    if not workspace.is_sample:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "sample.not_sample",
            "Only a sample workspace can be removed this way",
        )
    storage = get_storage()
    for key in await session.scalars(
        select(Attachment.storage_key).where(Attachment.workspace_id == workspace_id)
    ):
        await storage.delete(key)
    # Its exports, being prepared too: the file a running build writes is named already.
    for export_id in await session.scalars(
        select(Export.id).where(Export.workspace_id == workspace_id)
    ):
        await storage.delete(exports.storage_key(export_id))
    # Files of messages belong to no project: nothing cascades to their rows.
    await session.execute(
        delete(Attachment).where(
            Attachment.workspace_id == workspace_id, Attachment.project_id.is_(None)
        )
    )
    # The accounts its bots act through, with their tokens: a bot lives in one workspace.
    await session.execute(
        delete(User).where(
            User.id.in_(select(Bot.user_id).where(Bot.workspace_id == workspace_id)),
            User.kind == UserKind.BOT,
        )
    )
    await ask_conversations.forget_workspace(session, workspace_id)
    await people.remove_people(session, workspace_id)
    name = workspace.name
    session.expunge(workspace)
    # Content first (it cascades from its project), then the workspace with its levels,
    # members and audiences: content rows refer to levels without a cascade.
    await session.execute(delete(Project).where(Project.workspace_id == workspace_id))
    await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
    # The workspace is gone with its audit trail scope: the event is recorded for the instance.
    await events.emit(
        session,
        "sample_workspace.remove",
        target_type="workspace",
        target_id=workspace_id,
        metadata={"name": name},
    )


async def add_personal_sample(session: AsyncSession, user: User, *, language: str = "en") -> None:
    """A few notes and pages in the personal workspace of ``user``. The caller commits."""
    personal = content.load(language)["personal"]
    workspace, project_id = (
        await session.execute(
            select(Workspace, Project.id)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .join(Project, Project.workspace_id == Workspace.id)
            .where(
                WorkspaceMember.user_id == user.id,
                Workspace.kind == WorkspaceKind.PERSONAL,
                Project.is_default,
            )
            .order_by(Workspace.created_at)
            .limit(1)
        )
    ).one()
    context = SampleContext(
        session=session,
        workspace=workspace,
        language=language,
        data={
            "memory": {"notes": personal["notes"]},
            "pages": {"pages": personal["pages"]},
        },
        people={OWNER: user.id},
        projects={"general": project_id},
    )
    await memory.add_notes(context)
    await documents.add_pages(context)
