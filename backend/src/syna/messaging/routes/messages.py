"""Messages, threads, reactions, pins, saved messages and attachments."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from syna.auth.principal import PrincipalDep, SessionPrincipalDep, allow_guests
from syna.db import SessionDep
from syna.errors import ApiError, declares, responses
from syna.messaging import buttons, language, messages, reminders, taking_out
from syna.messaging.access import (
    ConversationAccess,
    ConversationDep,
    lock_person,
    may_wake_assistant,
    require_access,
)
from syna.messaging.models import Message
from syna.messaging.schemas import (
    ButtonPress,
    ConversationFilePage,
    MessageAttachmentOut,
    MessageCreate,
    MessageForward,
    MessageOut,
    MessagePage,
    MessageRowCreate,
    MessageUpdate,
    PollCreate,
    PollVote,
    RevisionOut,
    SavedMessageOut,
    ThreadOut,
    ThreadSummaryPage,
)
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.realtime.hub import SNAPSHOT_RESPONSE, read_snapshot
from syna.storage.download import content_response

router = APIRouter()

PageSize = Annotated[int, Query(ge=1, le=200)]
EmojiPath = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^\S+$")]


def _one_anchor(detail: str) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "messaging.one_anchor", detail)


@declares(404)
async def message_access(
    message_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> tuple[Message, ConversationAccess]:
    """Dependency for routes with a ``message_id`` path parameter."""
    return await messages.require_message(session, principal, message_id)


MessageDep = Annotated[tuple[Message, ConversationAccess], Depends(message_access)]


@router.put("/messages/{message_id}/reminder", responses=responses(404, 422))
async def set_message_reminder(
    message_id: uuid.UUID,
    payload: reminders.ReminderTime,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> reminders.ReminderTime:
    """Set or replace the caller's pending reminder for a message they can read."""
    reminder = await reminders.schedule(session, principal, message_id, payload.due_at)
    await session.commit()
    return reminder


allow_guests(set_message_reminder)


@router.get("/conversations/{conversation_id}/language", responses=responses(404))
async def get_language_tools(
    access: ConversationDep, principal: SessionPrincipalDep, session: SessionDep
) -> language.LanguageAvailability:
    """Whether the model of the workspace may work on the texts of this conversation."""
    return await language.availability(session, principal, access.conversation)


@router.post("/conversations/{conversation_id}/rewrite", responses=responses(404, 422, 429))
async def rewrite_draft(
    payload: language.RewriteRequest,
    access: ConversationDep,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> language.WrittenText:
    """The text of a message being written, changed as asked. Nothing is posted or saved."""
    return await language.rewrite(session, principal, access.conversation, payload)


@router.post("/messages/{message_id}/translation", responses=responses(404, 429))
async def translate_message(
    message_id: uuid.UUID,
    payload: language.TranslationRequest,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> language.WrittenText:
    """A message in the caller's language, for them alone: nothing is saved."""
    return await language.translate(session, principal, message_id, payload.language)


@router.post(
    "/conversations/{conversation_id}/messages",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 422, 429, 503),
)
async def post_message(
    payload: MessageCreate, access: ConversationDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    """Post a message. Everyone who can read the conversation can; posting in a public
    channel joins it. A mention of the assistant asks it only from a browser session: with
    an access token it stays text."""
    # The author's membership first, as whatever acts for a person in a conversation
    # takes it; access is read again after it, so a removal or a suspension either waits
    # for the post or is seen by it.
    await lock_person(
        session,
        principal.user_id,
        access.conversation.workspace_id,
        uses_token=principal.token_id is not None,
    )
    access = await require_access(session, principal, access.conversation.id)
    attempt = messages.attempt_of(payload, access.conversation.id)
    earlier = await messages.earlier_attempt(session, principal, attempt)
    if earlier is not None:
        return await messages.serialize_one(session, earlier, principal)
    message = await messages.post_message(
        session,
        access,
        body=payload.body,
        thread_root_id=payload.thread_root_id,
        broadcast=payload.broadcast,
        attachment_ids=payload.attachment_ids,
        wakes_assistant=may_wake_assistant(principal),
        buttons=buttons.of_bot(access, payload.buttons),
        attempt=attempt,
    )
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.get(
    "/conversations/{conversation_id}/messages",
    dependencies=[Depends(read_snapshot)],
    responses={**SNAPSHOT_RESPONSE, **responses(404, 422)},
)
async def list_messages(
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
    before: Annotated[uuid.UUID | None, Query(description="Messages older than this one.")] = None,
    after: Annotated[uuid.UUID | None, Query(description="Messages newer than this one.")] = None,
    around: Annotated[
        uuid.UUID | None, Query(description="This message with what surrounds it.")
    ] = None,
    limit: PageSize = 50,
) -> MessagePage:
    """A page of the history of a conversation: the newest messages by default."""
    if sum(anchor is not None for anchor in (before, after, around)) > 1:
        raise _one_anchor("Use one of before, after and around")
    return await messages.history(
        session,
        access.conversation,
        principal,
        before=before,
        after=after,
        around=around,
        limit=limit,
    )


@router.get("/conversations/{conversation_id}/pins")
async def list_pinned_messages(
    access: ConversationDep, principal: PrincipalDep, session: SessionDep
) -> list[MessageOut]:
    return await messages.list_pins(session, access.conversation, principal)


@router.get("/conversations/{conversation_id}/files")
async def list_conversation_files(
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
    limit: PageSize = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ConversationFilePage:
    """The files posted in a conversation, newest first."""
    return await messages.list_files(
        session, access.conversation, principal, limit=limit, offset=offset
    )


@router.post(
    "/conversations/{conversation_id}/attachments",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 413),
)
async def upload_message_attachment(
    conversation_id: uuid.UUID, file: UploadFile, principal: PrincipalDep, session: SessionDep
) -> MessageAttachmentOut:
    """Upload a file to attach to the next message: pass its id in `attachment_ids`."""
    attachment = await messages.upload_attachment(
        session,
        principal,
        conversation_id,
        file,
        file_name=file.filename,
        content_type=file.content_type,
    )
    await session.commit()
    return MessageAttachmentOut.model_validate(attachment)


@router.get(
    "/conversations/{conversation_id}/attachments/{attachment_id}/content",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}, **responses(404)},
)
async def download_message_attachment(
    attachment_id: uuid.UUID, access: ConversationDep, session: SessionDep
) -> StreamingResponse:
    """The content of a file of a conversation, for whoever can read the conversation."""
    return await content_response(await messages.get_attachment(session, access, attachment_id))


@router.get(
    "/messages/{message_id}",
    dependencies=[Depends(read_snapshot)],
    responses=SNAPSHOT_RESPONSE,
)
async def get_message(
    found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    return await messages.get_message(session, found[0], principal)


@router.patch("/messages/{message_id}", responses=responses(403, 409, 422))
async def edit_message(
    payload: MessageUpdate, found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    """Edit the caller's own message; the previous text stays in its history."""
    message, access = found
    await messages.edit_message(session, access, message, payload.body)
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.delete(
    "/messages/{message_id}", status_code=status.HTTP_204_NO_CONTENT, responses=responses(403, 409)
)
async def delete_message(found: MessageDep, session: SessionDep) -> None:
    message, access = found
    await messages.delete_message(session, access, message)
    await session.commit()


@router.post(
    "/messages/{message_id}/forward",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 429),
)
async def forward_message(
    payload: MessageForward, found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    """Post a message that quotes this one in another conversation of the workspace, not in
    a channel less confidential than its own. Its files stay with the original."""
    message, access = found
    posted = await taking_out.forward(
        session, principal, message, access, payload.conversation_id, payload.body
    )
    await session.commit()
    return await messages.serialize_one(session, posted, principal)


@router.post(
    "/messages/{message_id}/rows",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 422),
)
async def make_row_of_message(
    payload: MessageRowCreate, found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    """Make a row of a database from this message: its page quotes the message, at the level
    of the conversation or above, and the message lists it in ``row_ids``."""
    message, access = found
    await taking_out.make_row(
        session,
        principal,
        message,
        access,
        payload.database_id,
        title=payload.title,
        values=payload.values,
        template_id=payload.template_id,
    )
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.get("/messages/{message_id}/revisions")
async def list_message_revisions(
    found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> list[RevisionOut]:
    """The previous texts of an edited message, oldest first."""
    return await messages.list_revisions(session, found[0], principal)


@router.get(
    "/messages/{message_id}/thread",
    dependencies=[Depends(read_snapshot)],
    responses={**SNAPSHOT_RESPONSE, **responses(404, 422)},
)
async def get_thread(
    found: MessageDep,
    principal: PrincipalDep,
    session: SessionDep,
    before: uuid.UUID | None = None,
    after: uuid.UUID | None = None,
    around: Annotated[
        uuid.UUID | None, Query(description="A reply to load with its neighbors.")
    ] = None,
    limit: PageSize = 50,
) -> ThreadOut:
    """The thread of a message: its first message and a page of the replies."""
    if sum(anchor is not None for anchor in (before, after, around)) > 1:
        raise _one_anchor("Use one of before, after and around")
    message, access = found
    return await messages.thread(
        session, access, message, principal, before=before, after=after, around=around, limit=limit
    )


@router.put(
    "/messages/{message_id}/reactions/{emoji}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(409),
)
async def add_reaction(emoji: EmojiPath, found: MessageDep, session: SessionDep) -> None:
    message, access = found
    await messages.set_reaction(session, access, message, emoji, present=True)
    await session.commit()


@router.delete(
    "/messages/{message_id}/reactions/{emoji}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(409),
)
async def remove_reaction(emoji: EmojiPath, found: MessageDep, session: SessionDep) -> None:
    message, access = found
    await messages.set_reaction(session, access, message, emoji, present=False)
    await session.commit()


@router.post(
    "/conversations/{conversation_id}/polls",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 422, 429),
)
async def post_poll(
    payload: PollCreate, access: ConversationDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    """Ask the conversation to choose among some options."""
    await lock_person(
        session,
        principal.user_id,
        access.conversation.workspace_id,
        uses_token=principal.token_id is not None,
    )
    access = await require_access(session, principal, access.conversation.id)
    message = await messages.post_poll(session, access, **payload.model_dump())
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.put("/messages/{message_id}/vote", responses=responses(404, 409, 422))
async def vote_in_poll(
    payload: PollVote, found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    """Choose in a poll, in place of what the caller chose before."""
    message, access = found
    await messages.vote(session, access, message, payload.options)
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.post("/messages/{message_id}/button", responses=responses(403, 404, 409, 422, 429))
async def press_message_button(
    payload: ButtonPress, found: MessageDep, principal: SessionPrincipalDep, session: SessionDep
) -> MessageOut:
    """Press a button of a bot's message. The first press answers for everyone: the bot
    receives `button.pressed` and the message shows who chose what. It takes a browser session
    of someone who is not a guest: an approval is a person's."""
    message, access = found
    await buttons.press(session, access, message, payload.button_id)
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.post("/messages/{message_id}/close-poll", responses=responses(403, 404, 409))
async def close_poll(found: MessageDep, principal: PrincipalDep, session: SessionDep) -> MessageOut:
    message, access = found
    await messages.close_poll(session, access, message)
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.put("/messages/{message_id}/pin", responses=responses(409))
async def pin_message(
    found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    message, access = found
    await messages.set_pinned(session, access, message, True)
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.delete("/messages/{message_id}/pin", responses=responses(409))
async def unpin_message(
    found: MessageDep, principal: PrincipalDep, session: SessionDep
) -> MessageOut:
    message, access = found
    await messages.set_pinned(session, access, message, False)
    await session.commit()
    return await messages.serialize_one(session, message, principal)


@router.put("/messages/{message_id}/saved", status_code=status.HTTP_204_NO_CONTENT)
async def save_message(found: MessageDep, session: SessionDep) -> None:
    message, access = found
    await messages.set_saved(session, access, message, True)
    await session.commit()


@router.delete("/messages/{message_id}/saved", status_code=status.HTTP_204_NO_CONTENT)
async def unsave_message(found: MessageDep, session: SessionDep) -> None:
    message, access = found
    await messages.set_saved(session, access, message, False)
    await session.commit()


@router.put("/messages/{message_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
async def follow_thread(found: MessageDep, session: SessionDep) -> None:
    """Be notified of the replies in the thread of this message."""
    message, access = found
    await messages.set_following(session, access, message, True)
    await session.commit()


@router.delete("/messages/{message_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
async def unfollow_thread(found: MessageDep, session: SessionDep) -> None:
    message, access = found
    await messages.set_following(session, access, message, False)
    await session.commit()


@router.get("/workspaces/{workspace_id}/threads", responses=responses(404))
async def list_my_threads(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    cursor: Annotated[
        uuid.UUID | None, Query(description="`next_cursor` of the last page.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> ThreadSummaryPage:
    """The threads the caller wrote, replied in or follows, latest activity first, with their
    unread counts. A thread of a conversation the caller cannot read now is not listed."""
    return await messages.list_my_threads(
        session, principal, access.workspace_id, cursor=cursor, limit=limit
    )


@router.get("/workspaces/{workspace_id}/saved-messages")
async def list_saved_messages(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))],
    principal: PrincipalDep,
    session: SessionDep,
    limit: PageSize = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SavedMessageOut]:
    """The messages the caller saved, the most recently saved first."""
    return await messages.list_saved(
        session, principal, access.workspace_id, limit=limit, offset=offset
    )
