"""What a person reads of the page shared with them.

The page is shown the way a public link shows it (``syna.sharing.content``), for this person:
up to the ceiling of the grant, with the rows a row rule gives them, never one it closes.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.comments import service as comments
from syna.comments import targets
from syna.comments.models import Comment, CommentThread
from syna.comments.targets import Target
from syna.grants import service
from syna.grants.models import GrantAccess
from syna.grants.schemas import GuestComment, GuestDiscussion, SharedPageRead
from syna.grants.service import Held
from syna.pages import dependencies
from syna.pages.models import PageKind
from syna.permissions import Principal
from syna.sharing import content
from syna.sharing.router import Reading, leave_out_unseen, read_page
from syna.storage.models import Attachment

# Pages, or rows, one person is served of what was shared with them.
MAX_PAGES = 2000
MAX_DISCUSSIONS = 100


async def open_grant(
    session: AsyncSession,
    principal: Principal,
    grant_id: uuid.UUID,
    page_id: uuid.UUID | None = None,
) -> tuple[Held, Reading, uuid.UUID]:
    """What the grant shows now and the page asked for, or 404 whatever the reason."""
    held = await service.held(session, principal, grant_id)
    if held is None:
        raise service.not_found()
    wanted = page_id or held.page_id
    database = held.kind is PageKind.DATABASE
    publication = await content.publication(
        session,
        page_id=held.page_id,
        project_id=held.project_id,
        ceiling=held.ceiling,
        include_subpages=held.include_inside or database,
        rows_only=not held.include_inside,
        rows_of=principal.user_id,
        content_of=wanted,
        limit=MAX_PAGES,
    )
    if publication is None or wanted not in publication.page_ids:
        raise service.not_found()
    reading = Reading(
        publication=publication,
        workspace_id=held.workspace_id,
        project_id=held.project_id,
        attachment_path=lambda attachment: (
            f"/api/v1/shared-pages/{grant_id}/pages/{wanted}/attachments/{attachment}"
        ),
        database_values=True,
        workspace_name=None,
        # A guest is told nobody's name; a member knows the people of the workspace.
        names_people=not held.is_guest,
    )
    await leave_out_unseen(session, reading)
    if wanted in publication.unseen:
        raise service.not_found()
    return held, reading, wanted


async def read(
    session: AsyncSession, principal: Principal, grant_id: uuid.UUID, page_id: uuid.UUID | None
) -> SharedPageRead:
    held, reading, wanted = await open_grant(session, principal, grant_id, page_id)
    page = await read_page(session, reading, wanted)
    if page is None:
        raise service.not_found()
    return SharedPageRead(
        page=page,
        can_comment=held.access.allows(GrantAccess.COMMENT),
        expires_at=held.expires_at,
    )


async def attachment(
    session: AsyncSession,
    principal: Principal,
    grant_id: uuid.UUID,
    page_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> Attachment:
    """A file the page shows; no other file is reachable this way."""
    _, reading, wanted = await open_grant(session, principal, grant_id, page_id)
    await content.render(
        session,
        reading.publication,
        {wanted},
        attachment_path=reading.attachment_path,
        workspace_id=reading.workspace_id,
        project_id=reading.project_id,
    )
    if attachment_id not in reading.publication.attachments:
        raise service.not_found()
    found = await session.get(Attachment, attachment_id)
    if found is None:
        raise service.not_found()
    return found


# --- Comments ---------------------------------------------------------------
# Only the discussions the person opened: those of the team stay with the team.


async def _target(
    session: AsyncSession, principal: Principal, grant_id: uuid.UUID, page_id: uuid.UUID
) -> tuple[Reading, Target]:
    held, reading, wanted = await open_grant(session, principal, grant_id, page_id)
    found = targets.get_type("page")
    target = await found.current(session, wanted) if found is not None else None
    if target is None or not held.access.allows(GrantAccess.COMMENT):
        raise service.not_found()
    return reading, target


def _own_threads(principal: Principal, page_id: uuid.UUID):
    return select(CommentThread).where(
        CommentThread.target_type == "page",
        CommentThread.target_id == page_id,
        CommentThread.created_by_id == principal.user_id,
    )


async def discussions(
    session: AsyncSession, principal: Principal, grant_id: uuid.UUID, page_id: uuid.UUID
) -> list[GuestDiscussion]:
    reading, target = await _target(session, principal, grant_id, page_id)
    threads = list(
        await session.scalars(
            _own_threads(principal, target.id)
            .order_by(CommentThread.created_at.desc(), CommentThread.id)
            .limit(MAX_DISCUSSIONS)
        )
    )
    rows = (
        await session.execute(
            select(Comment, User.name)
            .outerjoin(User, User.id == Comment.author_id)
            .where(
                Comment.thread_id.in_([thread.id for thread in threads]),
                Comment.deleted_at.is_(None),
                # An answer made from other content of the team stays with the team.
                ~dependencies.has_inputs(Comment.id),
            )
            .order_by(Comment.created_at, Comment.id)
        )
    ).all()
    titles = {page.id: page.title for page in reading.publication.pages}
    said: dict[uuid.UUID, list[tuple[Comment, str | None]]] = {thread.id: [] for thread in threads}
    for comment, name in rows:
        said[comment.thread_id].append((comment, name))
    return [
        GuestDiscussion(
            id=thread.id,
            resolved=thread.resolved_at is not None,
            comments=[
                GuestComment(
                    id=comment.id,
                    author=name,
                    mine=comment.author_id == principal.user_id,
                    text=_plain(
                        comment.body,
                        {c.author_id: who for c, who in said[thread.id] if who},
                        titles,
                    ),
                    created_at=comment.created_at,
                )
                for comment, name in said[thread.id]
            ],
        )
        for thread in threads
        if said[thread.id]
    ]


def _plain(
    body: list[dict] | None, people: dict[uuid.UUID | None, str], titles: dict[uuid.UUID, str]
) -> str:
    parts = []
    for node in body or []:
        attrs = node.get("attrs") or {}
        match node.get("type"):
            case "text":
                parts.append(str(node.get("text", "")))
            case "hardBreak":
                parts.append("\n")
            case "userMention":
                name = people.get(uuid.UUID(str(attrs.get("userId"))))
                parts.append(f"@{name}" if name else "@…")
            case "pageMention":
                parts.append(titles.get(uuid.UUID(str(attrs.get("pageId"))), "…"))
            case _:
                parts.append("…")
    return "".join(parts)


async def comment(
    session: AsyncSession,
    principal: Principal,
    grant_id: uuid.UUID,
    page_id: uuid.UUID,
    text: str,
    *,
    thread_id: uuid.UUID | None = None,
) -> None:
    """Open a discussion on the page, or answer in one the person opened."""
    _, target = await _target(session, principal, grant_id, page_id)
    body = [{"type": "text", "text": text}]
    if thread_id is None:
        await comments.create_thread(session, principal, target, body=body, quote=None)
        return
    thread = await session.scalar(
        _own_threads(principal, target.id)
        .where(CommentThread.id == thread_id)
        .with_for_update(of=CommentThread)
    )
    if thread is None:
        raise service.not_found()
    await comments.reply(session, principal, thread, target, body)
