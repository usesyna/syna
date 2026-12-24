"""Account-wide conversation list, history and preferences."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import AwareDatetime
from sqlalchemy import select

from syna.auth.principal import PrincipalDep, allow_guests, endpoints_of
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import (
    catch_up,
    conversations,
    global_messages,
    messages,
    reads,
    scheduled,
    search,
)
from syna.messaging.access import ConversationDep, readable_ids
from syna.messaging.models import Conversation, Message, NotifyLevel
from syna.messaging.routes.messages import PageSize, _one_anchor
from syna.messaging.schemas import (
    CommonWorkspace,
    GlobalConversationPage,
    GlobalDirectOpen,
    GlobalMessageCreate,
    GlobalMessagePage,
    GlobalReadPosition,
    GlobalThread,
    MessageAt,
    MessageOut,
    MessageSearchPage,
    PreferencesUpdate,
)
from syna.realtime.hub import SNAPSHOT_RESPONSE, read_snapshot_watermark

router = APIRouter(prefix="/global-messages")


# Capture the watermark before reading while letting later access checks see revocations.
@router.get(
    "/conversations",
    dependencies=[Depends(read_snapshot_watermark)],
    responses={**SNAPSHOT_RESPONSE, **responses(422)},
)
async def list_global_conversations(
    principal: PrincipalDep,
    session: SessionDep,
    kind: global_messages.Filter = "all",
    workspace_id: uuid.UUID | None = None,
    unread_only: bool = False,
    sidebar: Annotated[
        bool, Query(description="Only favourites, unread ones and those written in lately.")
    ] = False,
    q: Annotated[str | None, Query(max_length=80)] = None,
    cursor: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> GlobalConversationPage:
    return await global_messages.list_conversations(
        session,
        principal,
        kind=kind,
        workspace_id=workspace_id,
        unread_only=unread_only,
        sidebar=sidebar,
        q=q,
        cursor=cursor,
        limit=limit,
    )


@router.post("/direct", responses=responses(403, 404, 422))
async def open_global_direct(
    payload: GlobalDirectOpen,
    principal: PrincipalDep,
    session: SessionDep,
) -> GlobalThread:
    opened = await global_messages.open_direct(
        session,
        principal,
        payload.user_ids,
        payload.current_workspace_id,
        require_current_workspace=payload.require_current_workspace,
    )
    result = await global_messages.thread_info(session, principal, opened)
    await session.commit()
    return result


@router.put("/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_global_messages_read(principal: PrincipalDep, session: SessionDep) -> None:
    await global_messages.mark_all_read(session, principal)
    await session.commit()


@router.get("/people/{person_id}/workspaces-in-common")
async def workspaces_in_common(
    person_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
) -> list[CommonWorkspace]:
    return await global_messages.common_workspaces(session, principal, person_id)


@router.get(
    "/conversations/{conversation_id}",
    dependencies=[Depends(read_snapshot_watermark)],
    responses=SNAPSHOT_RESPONSE,
)
async def get_global_thread(
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> GlobalThread:
    result = await global_messages.thread_info(session, principal, access)
    await session.commit()
    return result


@router.get(
    "/conversations/{conversation_id}/messages",
    dependencies=[Depends(read_snapshot_watermark)],
    responses={**SNAPSHOT_RESPONSE, **responses(404, 422)},
)
async def list_global_messages(
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
    before: uuid.UUID | None = None,
    after: uuid.UUID | None = None,
    around: uuid.UUID | None = None,
    limit: PageSize = 50,
) -> GlobalMessagePage:
    if sum(anchor is not None for anchor in (before, after, around)) > 1:
        raise _one_anchor("Use one of before, after and around")
    allowed = await global_messages.sources(session, principal, access)
    positions = {
        source.conversation.id: source.conversation.last_seq for source in allowed if source.member
    }
    page = await global_messages.history(
        session,
        principal,
        allowed,
        before=before,
        after=after,
        around=around,
        limit=limit,
    )
    return GlobalMessagePage(
        **page.model_dump(),
        positions={
            source_id: positions[source_id]
            for source_id in await session.scalars(
                readable_ids(principal).where(Conversation.id.in_(positions))
            )
        }
        if positions and not page.has_newer
        else {},
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 422, 429),
)
async def post_global_message(
    payload: GlobalMessageCreate,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> MessageOut:
    message = await global_messages.post(session, principal, access, payload)
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.post(
    "/conversations/{conversation_id}/scheduled-messages",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 422),
)
async def schedule_global_message(
    payload: scheduled.GlobalScheduledCreate,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> scheduled.ScheduledOut:
    target = await global_messages.lock_write_target(
        session,
        principal,
        access,
        thread_root_id=payload.thread_root_id,
        attachment_conversation_id=payload.attachment_conversation_id
        if payload.attachment_ids
        else None,
    )
    row = await scheduled.create(session, principal, target, payload)
    await session.commit()
    return scheduled.out(row)


@router.get("/conversations/{conversation_id}/search")
async def search_global_thread(
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
) -> MessageSearchPage:
    allowed = await global_messages.sources(session, principal, access)
    return await search.search_messages(
        session,
        principal,
        None,
        query=q,
        conversation_ids=[source.conversation.id for source in allowed],
        limit=limit,
        offset=offset,
    )


@router.get("/conversations/{conversation_id}/message-at")
async def find_message_at(
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
    moment: Annotated[
        AwareDatetime, Query(description="A date and time with its offset from UTC.")
    ],
) -> MessageAt:
    """Where to open the history to read it from a day on."""
    allowed = await global_messages.sources(session, principal, access)
    return MessageAt(
        message_id=await global_messages.message_at(session, principal, allowed, moment)
    )


@router.post("/conversations/{conversation_id}/catch-up", responses=responses(404, 429))
async def catch_up_on_conversation(
    access: ConversationDep,
    payload: catch_up.CatchUpRequest,
    principal: PrincipalDep,
    session: SessionDep,
) -> catch_up.CatchUp:
    """What the caller missed since a message, in a few sentences written for them alone."""
    allowed = await global_messages.sources(session, principal, access)
    return await catch_up.write(session, principal, allowed, payload.since, payload.language)


@router.get("/conversations/{conversation_id}/pins")
async def list_global_pins(
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
    limit: PageSize = 100,
) -> list[MessageOut]:
    allowed = await global_messages.sources(session, principal, access)
    rows = await session.scalars(
        select(Message)
        .where(
            Message.conversation_id.in_([item.conversation.id for item in allowed]),
            Message.conversation_id.in_(readable_ids(principal)),
            Message.pinned_at.is_not(None),
        )
        .order_by(Message.pinned_at.desc(), Message.id.desc())
        .limit(limit)
    )
    return await messages.serialize(session, list(rows), principal)


@router.put("/conversations/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_global_thread_read(
    payload: GlobalReadPosition,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> None:
    changed = []
    for source in await global_messages.sources_for_update(session, principal, access):
        seq = payload.positions.get(source.conversation.id)
        if source.member and seq is not None and seq > source.member.last_read_seq:
            state = await reads.set_read_position(session, source, observed_seq=seq, announce=False)
            changed.append((source, state))
    for source, state in changed:
        await reads.publish_read_position(session, source, state)
    await session.commit()


@router.patch("/conversations/{conversation_id}/preferences", responses=responses(409))
async def update_global_preferences(
    payload: PreferencesUpdate,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> GlobalThread:
    changed = []
    for source in await global_messages.sources_for_update(session, principal, access):
        notify = payload.notify
        if (
            payload.muted is False
            and notify is None
            and source.member
            and source.member.notify is NotifyLevel.NOTHING
        ):
            notify = NotifyLevel.ALL
        member = await conversations.set_preferences(
            session,
            source,
            notify=notify,
            muted=payload.muted,
            muted_until=payload.muted_until,
            announce=False,
        )
        changed.append((source, member))
    for source, member in changed:
        await conversations.publish_preferences(session, source, member)
    result = await global_messages.thread_info(session, principal, access)
    await session.commit()
    return result


# A guest never uses the models of the workspace.
allow_guests(*(end for end in endpoints_of(router) if end is not catch_up_on_conversation))
