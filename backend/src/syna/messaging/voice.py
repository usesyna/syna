"""Voice messages: what is said in a recording attached to a message, written out.

A recording is an attachment whose type is ``audio/*``. When the instance has a model for it
(``SYNA_TRANSCRIPTION_MODEL``) a job writes it out after the message is posted and the readers
of the conversation receive the message again with the text. The recording is sent to a
provider only within the external processing ceiling of the workspace; a direct conversation
has no level, so there any ceiling keeps it in Syna.
"""

import uuid
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, llm
from syna.db import SessionLocal
from syna.llm import config as llm_config
from syna.messaging.messages import publish_update
from syna.messaging.models import Conversation, Message, MessageAttachment, TranscriptState
from syna.permissions import UNLIMITED_CLEARANCE
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment

TASK = "messaging.transcribe"
MAX_TEXT = 20_000
# A recording still waiting after this long lost its job.
STALE_AFTER = timedelta(hours=25)


async def request(session: AsyncSession, message_id: uuid.UUID) -> None:
    """Ask for the recordings of a new message to be written out."""
    if not llm_config.get_environment().transcription_model:
        return
    waiting = await session.scalars(
        update(MessageAttachment)
        .where(
            MessageAttachment.message_id == message_id,
            MessageAttachment.attachment_id.in_(
                select(Attachment.id).where(Attachment.content_type.like("audio/%"))
            ),
        )
        .values(transcript_state=TranscriptState.PENDING)
        .returning(MessageAttachment.id)
    )
    for recording_id in waiting.all():
        await jobs.enqueue(
            session, TASK, idempotency_key=f"transcribe:{recording_id}", recording_id=recording_id
        )


async def _write_out(recording_id: uuid.UUID) -> str | None:
    """The text of a recording, or None when it cannot be written out."""
    async with SessionLocal() as session:
        found = (
            await session.execute(
                select(Attachment, Conversation, Message.author_id)
                .join(MessageAttachment, MessageAttachment.attachment_id == Attachment.id)
                .join(Conversation, Conversation.id == MessageAttachment.conversation_id)
                .join(Message, Message.id == MessageAttachment.message_id)
                .where(MessageAttachment.id == recording_id)
            )
        ).one_or_none()
    if found is None:
        return None
    file, conversation, author_id = found
    level = conversation.level_rank
    try:
        chunks = await get_storage().open(file.storage_key)
        data = b"".join([chunk async for chunk in chunks])
        text = await llm.transcribe(
            data,
            file.file_name,
            feature="messaging.voice",
            max_level_rank=UNLIMITED_CLEARANCE if level is None else level,
            workspace_id=conversation.workspace_id,
            user_id=author_id,
        )
    except llm.ProviderError as exc:
        if exc.retryable:
            raise
        return None
    except (llm.LlmError, BlobNotFound):
        return None
    return text[:MAX_TEXT]


async def _store(recording_id: uuid.UUID, text: str | None) -> None:
    async with SessionLocal() as session:
        row = await session.get(MessageAttachment, recording_id, with_for_update=True)
        if row is None or row.message_id is None or row.transcript_state is TranscriptState.DONE:
            return
        row.transcript = text
        row.transcript_state = TranscriptState.FAILED if text is None else TranscriptState.DONE
        await session.flush()
        message = await session.get_one(Message, row.message_id)
        conversation = await session.get_one(Conversation, row.conversation_id)
        await publish_update(session, conversation, message)
        await session.commit()


@jobs.task(TASK)
async def transcribe(*, recording_id: str) -> None:
    await _store(uuid.UUID(recording_id), await _write_out(uuid.UUID(recording_id)))


@jobs.sweeper("messaging.sweep_transcripts", cron="*/10 * * * *")
async def sweep_transcripts(session: AsyncSession) -> int:
    """Give up on the recordings whose job never finished: the audio stays, without text."""
    abandoned = await session.scalars(
        update(MessageAttachment)
        .where(
            MessageAttachment.transcript_state == TranscriptState.PENDING,
            MessageAttachment.created_at < func.now() - STALE_AFTER,
        )
        .values(transcript_state=TranscriptState.FAILED)
        .returning(MessageAttachment.id)
    )
    return len(abandoned.all())
