"""Manage document audiences under the same project lock as page tree changes."""

import hmac
import json
import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from sqlalchemy import (
    Uuid,
    all_,
    and_,
    delete,
    exists,
    func,
    inspect,
    literal,
    null,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from syna import events, permissions, realtime, weblinks
from syna.audiences import service as audiences
from syna.audiences.models import Audience, AudienceMember
from syna.auth.models import User
from syna.config import get_settings
from syna.db import matches_ids
from syna.errors import ApiError
from syna.files.models import MemoryFile
from syna.memory import service as memory
from syna.memory.content import Provenance
from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging.models import Conversation
from syna.notifications import registry
from syna.pages import dependencies, service
from syna.pages.models import (
    PRIVATE_PAGE_KINDS,
    ContentDependency,
    Page,
    PageKind,
    PageReference,
    ReferenceTarget,
)
from syna.pages.schemas import (
    PageAudienceMember,
    PagePrivacy,
    PagePrivacyChange,
    PagePrivacyOrigin,
    PagePrivacyPreview,
    PrivatePagePerson,
)
from syna.retention import copies
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard
from syna.workspaces import people as known_people
from syna.workspaces.models import Role, Workspace, WorkspaceMember


async def details(session: AsyncSession, found: service.PageAccess) -> PagePrivacy:
    page = found.page
    audience = (
        await session.get(Audience, page.audience_id, options=[undefer(Audience.origin)])
        if page.audience_id
        else None
    )
    overview = permissions.workspace_access_overview(page.workspace_id).subquery()
    rows = (
        await session.execute(
            select(User.id, User.name)
            .join(overview, overview.c.user_id == User.id)
            .where(overview.c.project_id == page.project_id)
            .order_by(User.name, User.id)
        )
    ).all()
    eligible = await permissions.readers_of(
        session, page.workspace_id, page.project_id, page.level_rank, {row.id for row in rows}
    )
    members = await audiences.list_audience_members(session, audience.id) if audience else eligible
    return PagePrivacy(
        owner_id=audience.page_owner_id if audience else None,
        people=[
            PrivatePagePerson(
                user_id=row.id,
                name=row.name,
                eligible=row.id in eligible,
                reader=row.id in members and row.id in eligible,
            )
            for row in rows
        ],
        origin=PagePrivacyOrigin(**audience.origin) if audience and audience.origin else None,
    )


async def change(
    session: AsyncSession, found: service.PageAccess, change: PagePrivacyChange
) -> PagePrivacyPreview:
    # Imported here: sharing reads databases, whose import comes back to this module.
    from syna.sharing.content import attachment_ids

    permissions.ensure_browser_session(found.principal)
    if change.confirm and change.mode == "project":
        # Invites lock the workspace; role, clearance and project grants lock the
        # membership. Account reactivation locks the user. Take them in grant order.
        await session.execute(
            select(Workspace.id)
            .where(Workspace.id == found.page.workspace_id)
            .with_for_update(read=True)
        )
    found = await service._relock(session, found, Role.EDITOR, in_trash=False)
    page, actor = found.page, found.access.user_id
    if change.confirm and change.mode == "project":
        await permissions.lock_readers(session, page.workspace_id)
    state = await details(session, found)
    if page.audience_id:
        if state.owner_id != actor or change.mode not in {"members", "project"}:
            raise ApiError(403, "page.private_owner", "Only the private page owner may share it")
    elif change.mode not in {"author", "self"} or (
        actor != page.created_by_id and not found.access.role.at_least(Role.ADMIN)
    ):
        raise ApiError(
            403,
            "page.private_author",
            "Only the author or a project admin may make this page private",
        )
    if not await service._full_clearance(session, found):
        raise ApiError(
            403, "page.private_clearance", "Changing tree sharing requires full clearance"
        )
    above = page.parent_id and await session.scalar(
        select(Page.audience_id).where(Page.id == page.parent_id)
    )
    # One that is already for fewer people than the private page it is in may be for others of
    # those, and never for anybody else.
    if above and not (
        page.audience_id not in (None, above)
        and change.mode == "members"
        and {*change.member_ids, actor} <= await audiences.list_audience_members(session, above)
    ):
        raise ApiError(
            409,
            "page.private_parent",
            "Change sharing on the private parent or move this page first",
        )
    eligible = {person.user_id for person in state.people if person.eligible}
    current = {person.user_id for person in state.people if person.reader}
    owner_id = state.owner_id or (actor if change.mode == "self" else page.created_by_id)
    wanted = eligible if change.mode == "project" else {owner_id}
    if change.mode == "members":
        wanted |= change.member_ids
    if not wanted <= eligible:
        raise ApiError(
            422,
            "page.private_ineligible",
            "Everyone selected must have project access and sufficient clearance",
        )
    tree = select(
        service._subtree(page.id, Page.audience_id.is_not_distinct_from(page.audience_id)).c.id
    )
    rows = (
        await session.execute(
            select(
                Page.id, Page.kind, Page.audience_id, Page.cover_attachment_id, Page.content_json
            ).where(Page.id.in_(tree))
        )
    ).all()
    if any(
        row.audience_id != page.audience_id or row.kind not in PRIVATE_PAGE_KINDS for row in rows
    ) or await session.scalar(
        select(Whiteboard.id).where(Whiteboard.parent_page_id.in_(tree)).limit(1)
    ):
        raise ApiError(
            409, "page.private_tree", "Sharing requires a tree of documents with the same audience"
        )
    files = {file for row in rows for file in attachment_ids(row.content_json)}
    if any(row.cover_attachment_id for row in rows) or files - await _following(
        session, [row.id for row in rows], files
    ):
        raise ApiError(409, "page.private_files", "Remove project files before changing privacy")

    if change.mode == "project" or wanted - current:
        for child_id, rank in await session.execute(
            select(Page.id, Page.level_rank).where(Page.id.in_(tree))
        ):
            await dependencies.check_place(
                session, found.principal, child_id, page.workspace_id, page.project_id, rank
            )

    # People without the project: what they were given ends when the page is kept for some
    # people, and what is shared around it shows it to them once it is opened again.
    gained_outside: list[PageAudienceMember] = []
    lost_outside: list[PageAudienceMember] = []
    unshared: list[PageAudienceMember] = []
    if not page.audience_id:
        lost_outside = [
            PageAudienceMember(user_id=given.user_id, name=given.name)
            for given in await service._given(session, page.id)
            if given.ceiling >= page.level_rank
        ]
        if service.given_on_lookup:
            unshared = [
                PageAudienceMember(user_id=user_id, name=name)
                for user_id, name in await service.given_on_lookup(session, [r.id for r in rows])
            ]
    elif change.mode == "project":
        gained_outside = [
            PageAudienceMember(user_id=given.user_id, name=given.name)
            for given in await service._given(session, page.parent_id)
            if given.inside is not None and given.inside >= page.level_rank
        ]

    def people(ids: set) -> list[PageAudienceMember]:
        return [
            PageAudienceMember(user_id=p.user_id, name=p.name)
            for p in state.people
            if p.user_id in ids
        ]

    binding = json.dumps(
        [
            str(page.id),
            str(actor),
            change.mode,
            str(owner_id),
            sorted(map(str, current)),
            sorted(map(str, wanted)),
            sorted(str(person.user_id) for person in gained_outside),
        ]
    ).encode()
    token = hmac.digest(
        get_settings().secret_key.get_secret_value().encode(), binding, "sha256"
    ).hex()
    if change.confirm and change.mode == "project" and change.preview_token != token:
        raise ApiError(
            409, "page.preview_changed", "Preview the current audience before confirming"
        )
    lists = {
        "gained": people(wanted - current) + gained_outside,
        "lost": people(current - wanted) + lost_outside,
        "unshared": unshared,
    }
    known = await known_people.seen(session, found.principal, page.workspace_id)
    told = {
        name: [person for person in those if known is None or person.user_id in known]
        for name, those in lists.items()
    }
    everybody, named = (
        {person.user_id for those in one.values() for person in those} for one in (lists, told)
    )
    preview = PagePrivacyPreview(preview_token=token, **told, hidden_people=len(everybody - named))
    if not change.confirm:
        return preview
    # Serialize owner removal with granting this audience. The member.remove
    # subscriber closes the newly created audience if removal commits second.
    locked = await session.scalar(
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.workspace_id == page.workspace_id, WorkspaceMember.user_id == owner_id
        )
        .with_for_update(read=True)
    )
    if not locked:
        raise ApiError(409, "page.private_ineligible", "The selected owner has left the workspace")
    found = await service.get_page(session, found.principal, page.id, Role.EDITOR, in_trash=False)
    page_was_kept = page.audience_id is not None
    audience_id = None
    if change.mode != "project":
        shared_elsewhere = page.audience_id and await session.scalar(
            select(Page.id)
            .where(Page.audience_id == page.audience_id, Page.id.not_in(tree))
            .limit(1)
        )
        if page.audience_id and not shared_elsewhere:
            await audiences.set_audience_members(session, page.audience_id, wanted)
            audience_id = page.audience_id
            # It is for who was chosen here now, and not for who it was kept for before it came.
            await session.execute(
                update(Audience).where(Audience.id == audience_id).values(origin=None)
            )
        else:
            audience = await audiences.create_audience(
                session, page.workspace_id, wanted, page_owner_id=owner_id
            )
            audience_id = audience.id
    ids = [row.id for row in rows]
    await session.execute(
        update(Page).where(matches_ids(Page.id, ids)).values(audience_id=audience_id)
    )
    # Change every mirror before propagating to facts with evidence on multiple subpages.
    mirrors = await session.scalars(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE,
            matches_ids(MemoryItem.external_id, [str(i) for i in ids]),
        )
    )
    await memory.set_audience(
        session,
        list(mirrors),
        audience_id,
        retire_conflicts=True,
        writer=Provenance.of(found.principal),
    )
    if page_was_kept and audience_id is not None and current - wanted:
        ids += await _narrow_inside(session, page, current - wanted, Provenance.of(found.principal))
    await events.emit(
        session,
        "page.change_privacy",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={
            "private": audience_id is not None,
            "page_ids": ids,
            "gained": len(preview.gained),
            "lost": len(preview.lost),
        },
        payload={
            "page_ids": ids,
            "notify_author": page.created_by_id
            if change.mode == "self" and owner_id != page.created_by_id
            else None,
        },
    )
    recipients = sorted(current | wanted)
    for start in range(0, len(recipients), 100):
        await realtime.publish_ephemeral(
            session,
            "access.changed",
            {"workspace_id": page.workspace_id},
            realtime.to_users(recipients[start : start + 100], workspace_id=page.workspace_id),
        )
    return preview


async def _following(
    session: AsyncSession, page_ids: list[uuid.UUID], files: set[uuid.UUID]
) -> set[uuid.UUID]:
    """Of these files, those that came from another product with one of these pages, and that no
    other page shows: they are read by who reads their page, whatever becomes of it
    (``imports.service``)."""
    from syna.imports.models import ImportAsset

    if not files:
        return set()
    return set(
        await session.scalars(
            select(ImportAsset.attachment_id).where(
                matches_ids(ImportAsset.attachment_id, files),
                matches_ids(ImportAsset.page_id, page_ids),
                ImportAsset.atlassian_import_id.is_not(None),
                ~exists().where(MemoryFile.attachment_id == ImportAsset.attachment_id),
                ~exists().where(
                    PageReference.target_id == ImportAsset.attachment_id,
                    PageReference.target_type == ReferenceTarget.ATTACHMENT,
                    PageReference.page_id.not_in(page_ids),
                ),
            )
        )
    )


async def withdraw_derived(session: AsyncSession, event: events.Event) -> None:
    """Close saved pages and tasks before a source restriction commits.

    Consume the dependency once. Mirrors, further saved answers, existing public
    links and archives receive the same privacy event as for a manual change.
    """
    if event.action in ("page.move", "whiteboard.move") and session.info.get("project_merge"):
        return
    if event.action == "page.move" and not event.metadata.get("page_ids"):
        return
    if event.action == "page.change_privacy" and event.metadata.get("private") is False:
        return
    if event.action == "page.change_level" and event.metadata.get("to", 1) <= event.metadata.get(
        "from", 0
    ):
        return
    if event.action == "memory_item.change_audience" and event.metadata.get("to") is None:
        return
    if event.metadata.get("widening"):
        return
    sources = {
        uuid.UUID(str(i))
        for i in (
            *event.payload.get("page_ids", []),
            *event.metadata.get("page_ids", []),
            *event.payload.get("whiteboard_ids", []),
            *event.payload.get("source_ids", []),
            event.target_id,
        )
        if i
    }
    if event.action == "project.change_visibility":
        if event.metadata["to"] != "private":
            return
        for model in (Page, MemoryItem, Whiteboard, Conversation, Attachment):
            sources.update(
                await session.scalars(select(model.id).where(model.project_id == event.target_id))
            )
    if event.target_type == "page":
        sources.update(
            await session.scalars(
                select(MemoryItem.id).where(
                    MemoryItem.kind == MemoryKind.PAGE,
                    matches_ids(MemoryItem.external_id, [str(i) for i in sources]),
                )
            )
        )
    retained = event.payload.get("retained_ids", [])
    unaffected = all_(literal(retained, ARRAY(Uuid)))
    records = (
        []
        if session.info.get("legacy_page_sources")
        else (
            (
                await session.execute(
                    delete(ContentDependency)
                    .where(
                        ContentDependency.source_ids.overlap(sorted(sources)),
                        ContentDependency.target_id != unaffected,
                    )
                    .returning(ContentDependency)
                )
            )
            .scalars()
            .all()
        )
    )
    page_ids = {dep.target_id for dep in records if dep.target_kind == "page"}
    derived = list(
        await session.scalars(
            select(Page)
            .where(
                Page.id.in_(page_ids) | Page.source_ids.overlap(sorted(sources)),
                Page.id != unaffected,
            )
            .order_by(Page.id)
            .with_for_update()
        )
    )
    await withdraw_records(session, records, derived)


async def withdraw_records(session, records, derived):
    """Withdraw the content of consumed records, including during legacy reconciliation."""
    # The values of a row are locked before its page, as a write of them does.
    for dep in sorted(records, key=lambda dep: not dep.target_kind.startswith(dependencies.VALUES)):
        if dep.target_kind == "living_block":
            from syna.automations.models import AutomationPageBlock
            from syna.automations.provenance import blank

            binding = await session.get(
                AutomationPageBlock, dep.target_id, with_for_update=True, populate_existing=True
            )
            if binding is not None and binding.input_ids:
                await blank(session, binding)
        elif dep.target_kind == "memory_item":
            await memory.purge_item(session, dep.target_id, reason="source_withdrawn")
        elif dep.target_kind == "message":
            from syna.messaging import messages
            from syna.messaging.models import Message, MessageRevision

            place = await session.scalar(
                select(Message.conversation_id).where(Message.id == dep.target_id)
            )
            if place is None:
                continue
            await messages.share_conversation(session, place)
            msg = await session.get(
                Message, dep.target_id, with_for_update=True, populate_existing=True
            )
            if msg is not None and msg.deleted_at is None:
                await copies.keep(
                    session,
                    dep.workspace_id,
                    (Message, Message.id == msg.id),
                    (MessageRevision, MessageRevision.message_id == msg.id),
                )
                await messages.remove_content(
                    session, await session.get_one(Conversation, msg.conversation_id), msg
                )
        elif dep.target_kind == "whiteboard":
            await _withdraw_board_write(session, dep)
        elif dep.target_kind in (dependencies.BLOCKS, dependencies.PAST_BLOCKS):
            await _withdraw_page_blocks(session, dep)
        elif dep.target_kind in (dependencies.VALUES, dependencies.PAST_VALUES):
            await _withdraw_values(session, dep)
        elif dep.target_kind == dependencies.COMMENT:
            from syna.comments import service as comments

            await comments.withdraw(session, dep.target_id)
    await _close_saved_pages(session, derived)


async def _withdraw_values(session: AsyncSession, dep: ContentDependency) -> None:
    """Empty the title or the values a write gave to a page or a row, those still as it left
    them: what someone wrote over them is theirs."""
    from syna.databases import row_access, rows
    from syna.databases.models import DatabaseRow
    from syna.pages import mirror
    from syna.pages.models import PageRevision

    marks = set(dep.element_ids or ())
    row = await session.get(
        DatabaseRow, dep.target_id, with_for_update=True, populate_existing=True
    )
    page = await session.get(Page, dep.target_id, with_for_update=True, populate_existing=True)
    if page is None:
        return
    values = dict(row.values) if row is not None else {}
    kept = {
        key: value
        for key, value in values.items()
        if dependencies.value_mark(key, value) not in marks
    }
    title = dependencies.value_mark(dependencies.TITLE, page.title) in marks
    # A title is in the history too, also once the page has another.
    if kept != values or any(mark.startswith(f"{dependencies.TITLE}:") for mark in marks):
        await copies.keep(
            session,
            dep.workspace_id,
            (Page, Page.id == page.id),
            (PageRevision, PageRevision.page_id == page.id),
            (DatabaseRow, DatabaseRow.id == page.id),
        )
    # The title goes back to the last one it had from someone.
    earlier = ""
    for revision in await session.scalars(
        select(PageRevision)
        .where(PageRevision.page_id == page.id)
        .order_by(PageRevision.created_at, PageRevision.id)
        .with_for_update()
    ):
        if dependencies.value_mark(dependencies.TITLE, revision.title) in marks:
            revision.title = ""
        elif revision.title and revision.level_rank <= page.level_rank:
            earlier = revision.title
    if kept == values and not title:
        return
    if title:
        page.title = earlier
    if row is not None:
        row.values = kept
        row.version += 1
    page.updated_at = datetime.now(UTC)
    await session.flush()
    await memory.remove_page_mirror(session, page.id, purge=True, reason="source_withdrawn")
    await mirror.request_sync(session, page.id)
    if row is not None:
        # A person the write named may have read the row for that alone.
        await row_access.sync(session, page.parent_id, [page.id])
        await rows.announce_automation_change(session, page.id)


async def _withdraw_page_blocks(session: AsyncSession, dep: ContentDependency) -> None:
    """Take the blocks copied into a page out of it and out of every revision it kept,
    leaving the rest of the page, its place and its sub-pages as they are."""
    from syna.pages import document
    from syna.pages.models import PageRevision
    from syna.pages.realtime import STORED_CHANNEL

    state = await session.scalar(
        select(Page.state).where(Page.id == dep.target_id).with_for_update()
    )
    if state is None:
        return
    await copies.keep(
        session,
        dep.workspace_id,
        (Page, Page.id == dep.target_id),
        (PageRevision, PageRevision.page_id == dep.target_id),
    )
    blocks = set(dep.element_ids or ())
    doc = document.load(state)
    if document.remove_blocks(doc, blocks):
        text, snapshot = document.derive(doc)
        await service.store_content(
            session,
            dep.target_id,
            state=doc.get_update(),
            text=text,
            snapshot=snapshot,
            editor_id=None,
        )
        await memory.remove_page_mirror(
            session, dep.target_id, purge=True, reason="source_withdrawn"
        )
    # After the store, which may have kept the state it replaced as a revision.
    revisions = await session.scalars(
        select(PageRevision)
        .where(PageRevision.page_id == dep.target_id)
        .options(undefer(PageRevision.state))
        .with_for_update()
    )
    for revision in revisions:
        kept = document.load(revision.state)
        if document.remove_blocks(kept, blocks):
            revision.state = kept.get_update()
    await session.flush()
    await session.execute(select(func.pg_notify(STORED_CHANNEL, str(dep.target_id))))


async def _withdraw_board_write(session, dep):
    from syna.pages import document
    from syna.pages.realtime import STORED_CHANNEL
    from syna.whiteboards import document as drawing
    from syna.whiteboards import service as boards

    row = (
        await session.execute(
            select(Whiteboard, Whiteboard.state)
            .where(Whiteboard.id == dep.target_id)
            .with_for_update()
        )
    ).one_or_none()
    if row is None:
        return
    board, state = row
    await copies.keep(session, dep.workspace_id, (Whiteboard, Whiteboard.id == board.id))
    if dep.element_ids is None:
        board.title = ""
        # Earlier data migrations also withdraw writes, before the icon column exists.
        connection = await session.connection()
        columns = await connection.run_sync(lambda sync: inspect(sync).get_columns("whiteboards"))
        if any(column["name"] == "icon" for column in columns):
            board.icon = None
    board.preview = board.preview_type = None
    doc = document.load(state)
    scene = drawing.scene(doc)
    removed = set(dep.element_ids or ())
    drawing.replace_scene(
        doc, [e for e in scene["elements"] if e["id"] not in removed], scene["files"]
    )
    text, snapshot = drawing.derive(doc)
    await boards.store_content(
        session, board.id, state=doc.get_update(), text=text, snapshot=snapshot, editor_id=None
    )
    await memory.remove_page_mirror(session, board.id, purge=True, reason="source_withdrawn")
    await session.execute(select(func.pg_notify(STORED_CHANNEL, str(board.id))))


async def close_saved_pages(session: AsyncSession, derived: list[Page]) -> None:
    """Entry point of revision 0973cd0667c4, before the dependency table exists."""
    session.info["legacy_page_sources"] = True
    try:
        await _close_saved_pages(session, derived)
    finally:
        session.info.pop("legacy_page_sources")


async def _close_saved_pages(session: AsyncSession, derived: list[Page]) -> None:
    for page in derived:
        page.source_ids = []
    await session.flush()
    for page in derived:
        await service._drop_cover_image(session, page)
        # Rows belong to their database. Independent documents and boards can stand alone.
        await session.execute(
            update(Page)
            .where(Page.parent_id == page.id, Page.kind != PageKind.ROW)
            .values(parent_id=None)
        )
        await session.execute(
            update(Whiteboard)
            .where(Whiteboard.parent_page_id == page.id)
            .values(parent_page_id=None)
        )
        if page.kind == PageKind.DATABASE:
            await _close_saved_pages(
                session,
                list(
                    await session.scalars(
                        select(Page).where(Page.parent_id == page.id, Page.kind == PageKind.ROW)
                    )
                ),
            )
        audience = await audiences.create_audience(session, page.workspace_id, ())
        page.audience_id = audience.id
        audience.closed_at = datetime.now(UTC)
        await session.flush()
        mirrors = list(
            await session.scalars(
                select(MemoryItem.id).where(
                    MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(page.id)
                )
            )
        )
        await memory.set_audience(session, mirrors, audience.id, retire_conflicts=True)
        await events.emit(
            session,
            "page.change_privacy",
            workspace_id=page.workspace_id,
            target_type="page",
            target_id=page.id,
            metadata={"private": True, "page_ids": [page.id]},
            payload={"page_ids": [page.id]},
        )


events.subscribe(
    withdraw_derived,
    actions=[
        "page.change_privacy",
        "page.change_level",
        "page.purge",
        "page.move",
        "page.trash",
        "memory_item.change_audience",
        "memory_item.raise_level",
        "project.change_visibility",
        "project.merged_into",
        "whiteboard.change_level",
        "whiteboard.move",
        "whiteboard.trash",
        "whiteboard.purge",
        "conversation.change_visibility",
        "conversation.change_level",
        "message.delete",
        "message.expunge",
        "attachment.purge",
        "memory_item.purge",
        "memory_item.trash",
    ],
)


def brought_in():
    """Whether pages kept in ``Audience`` came from another product."""
    from syna.atlassian_import.models import AtlassianObject

    return exists().where(
        Page.audience_id == Audience.id,
        Page.workspace_id == Audience.workspace_id,
        AtlassianObject.target_id == Page.id,
    )


async def _next_owners(
    session: AsyncSession, workspace_id: uuid.UUID, audience_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Of the members of each audience, the one who does most in the project of its pages."""
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    projects = (
        select(Page.audience_id, Page.project_id)
        .where(matches_ids(Page.audience_id, audience_ids))
        .distinct()
        .subquery()
    )
    ranks = {role: rank for rank, role in enumerate((Role.OWNER, Role.ADMIN, Role.EDITOR))}
    rows = await session.execute(
        select(AudienceMember.audience_id, AudienceMember.user_id, overview.c.role)
        .outerjoin(projects, projects.c.audience_id == AudienceMember.audience_id)
        .outerjoin(
            overview,
            and_(
                overview.c.user_id == AudienceMember.user_id,
                overview.c.project_id == projects.c.project_id,
            ),
        )
        .where(matches_ids(AudienceMember.audience_id, audience_ids))
    )
    found = sorted((id, ranks.get(role, len(ranks)), user_id) for id, user_id, role in rows)
    # The first of each: a dictionary keeps the last one it is given.
    return {id: user_id for id, _, user_id in reversed(found)}


async def _hand_over(session: AsyncSession, event: events.Event) -> None:
    """What came from another product was never of one person alone: when who may share it
    leaves, that passes to another of its readers and the page stays open to all of them."""
    from syna.atlassian_import.models import AtlassianReader

    gone = uuid.UUID(str(event.target_id))
    left = list(
        await session.scalars(
            select(Audience)
            .where(
                Audience.workspace_id == event.workspace_id,
                Audience.page_owner_id == gone,
                Audience.row_id.is_(None),
                Audience.closed_at.is_(None),
                brought_in(),
            )
            .order_by(Audience.id)
            .with_for_update()
        )
    )
    if not left:
        return
    ids = [audience.id for audience in left]
    await session.execute(
        delete(AudienceMember).where(
            matches_ids(AudienceMember.audience_id, ids), AudienceMember.user_id == gone
        )
    )
    owners = await _next_owners(session, event.workspace_id, ids)
    # Those who read it there and are not here yet: the first to come may share it.
    awaited = set(
        await session.scalars(
            select(AtlassianReader.audience_id).where(matches_ids(AtlassianReader.audience_id, ids))
        )
    )
    for audience in left:
        if audience.id in owners or audience.id in awaited:
            audience.page_owner_id = owners.get(audience.id)
    await session.flush()


async def _narrow_inside(
    session: AsyncSession, page: Page, lost: set[uuid.UUID], writer: Provenance
) -> list[uuid.UUID]:
    """What came from another product and is, in this page, for fewer people than it: who does
    not read the page any more does not read that either. Returns the pages changed. One that
    only they read is left to them."""
    tree = service._subtree(page.id)
    found: dict[uuid.UUID, list[uuid.UUID]] = {}
    for audience_id, page_id in await session.execute(
        select(Page.audience_id, Page.id)
        .join(Audience, Audience.id == Page.audience_id)
        .where(
            Page.id.in_(select(tree.c.id)),
            Page.audience_id != page.audience_id,
            Audience.row_id.is_(None),
            Audience.closed_at.is_(None),
            brought_in(),
        )
        .order_by(Page.audience_id, Page.id)
    ):
        found.setdefault(audience_id, []).append(page_id)
    changed = []
    for audience_id, page_ids in found.items():
        members = await audiences.list_audience_members(session, audience_id)
        if not members & lost or not members - lost:
            continue
        audience = await session.get_one(Audience, audience_id, with_for_update=True)
        elsewhere = await session.scalar(
            select(Page.id)
            .where(Page.audience_id == audience_id, Page.id.not_in(page_ids))
            .limit(1)
        )
        if elsewhere:
            audience = await audiences.create_audience(
                session,
                page.workspace_id,
                members - lost,
                page_owner_id=audience.page_owner_id,
            )
            await session.execute(
                update(Page).where(matches_ids(Page.id, page_ids)).values(audience_id=audience.id)
            )
        else:
            await audiences.set_audience_members(session, audience_id, members - lost)
        if audience.page_owner_id in lost:
            owners = await _next_owners(session, page.workspace_id, [audience.id])
            audience.page_owner_id = owners[audience.id]
            await session.flush()
        mirrors = await session.scalars(
            select(MemoryItem.id).where(
                MemoryItem.kind == MemoryKind.PAGE,
                matches_ids(MemoryItem.external_id, [str(id) for id in page_ids]),
            )
        )
        await memory.set_audience(
            session, list(mirrors), audience.id, retire_conflicts=True, writer=writer
        )
        changed += page_ids
    return changed


async def close_departed(session: AsyncSession, event: events.Event) -> None:
    await _hand_over(session, event)
    ids = list(
        await session.scalars(
            update(Audience)
            .where(
                Audience.workspace_id == event.workspace_id,
                Audience.page_owner_id == uuid.UUID(str(event.target_id)),
                Audience.closed_at.is_(None),
            )
            .values(closed_at=func.now())
            .returning(Audience.id)
        )
    )
    if ids:
        await session.execute(delete(AudienceMember).where(AudienceMember.audience_id.in_(ids)))


async def trash_closed(session: AsyncSession, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    expired = select(Audience.id).where(Audience.closed_at <= now - timedelta(days=30))
    rows = (
        await session.execute(
            update(Page)
            .where(Page.audience_id.in_(expired), Page.trashed_at.is_(None))
            .values(trashed_at=now)
            .returning(Page.id, Page.workspace_id)
        )
    ).all()
    for row in rows:
        await events.emit(
            session,
            "page.trash",
            workspace_id=row.workspace_id,
            target_type="page",
            target_id=row.id,
            payload={"page_ids": [row.id]},
        )


events.subscribe(close_departed, actions=["member.remove"])


class PrivacyNoticeSource:
    """A personal Inbox notice scoped to the workspace. It carries no page reference."""

    name = "page_privacy"

    def tenancy(self):
        # The notice is about its workspace: no project holds it.
        return select(Workspace.id, Workspace.id, null().cast(Uuid))

    def readable(self, principal, workspace_id):
        return permissions.workspace_scope(principal, workspace_id=workspace_id).with_only_columns(
            WorkspaceMember.workspace_id
        )

    async def readers(self, session, workspace_id, source_id, user_ids):
        if workspace_id != source_id:
            return set()
        return await permissions.members_with_access(session, workspace_id, user_ids)

    async def silenced(self, session, source_id, user_ids):
        return set()

    async def render(self, session, principal, notifications):
        scope = permissions.workspace_scope(principal).subquery()
        slugs = dict(
            (
                await session.execute(
                    select(Workspace.id, Workspace.slug)
                    .join(scope, scope.c.workspace_id == Workspace.id)
                    .where(Workspace.id.in_({n.workspace_id for n in notifications}))
                )
            ).all()
        )
        return {
            n.id: registry.Rendered(
                place=None, excerpt=None, path=weblinks.notifications(slugs[n.workspace_id])
            )
            for n in notifications
            if n.workspace_id in slugs
        }


registry.register_source(PrivacyNoticeSource())


@registry.on("page.change_privacy")
async def notify_author(session, event):
    author = event.payload.get("notify_author")
    if not author:
        return []
    return [
        registry.Notice(
            kind="page_made_private",
            workspace_id=event.workspace_id,
            user_ids=[author],
            source=registry.Ref("page_privacy", event.workspace_id),
            target=registry.Ref("notice", uuid.uuid4()),
            actor_id=event.actor_user_id,
        )
    ]
