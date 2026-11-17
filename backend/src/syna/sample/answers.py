"""Saved Ask Syna conversations of the owner, through the conversations service.

No model is called: each answer is written in the data and cites items of the
company, whose indexed passages become its sources, as a real answer would
keep them. They are shown again under the owner's current access like any
saved conversation.
"""

from sqlalchemy import select, update

from syna.ask import conversations
from syna.ask.models import AskConversation, AskTurn
from syna.ask.service import AskResult, AskSource
from syna.memory.models import MemoryItem
from syna.sample.content import OWNER, SampleContext
from syna.search.models import MemoryChunk
from syna.search.service import RetrievedChunk


async def _source(context: SampleContext, number: int, key: str) -> AskSource:
    session = context.session
    item = await session.get_one(MemoryItem, context.items[key])
    chunk = await session.scalar(
        select(MemoryChunk)
        .where(MemoryChunk.item_id == item.id)
        .order_by(MemoryChunk.ordinal)
        .limit(1)
    )
    assert chunk is not None, key
    passage = RetrievedChunk(
        chunk_id=chunk.id,
        item_id=item.id,
        workspace_id=item.workspace_id,
        project_id=item.project_id,
        kind=item.kind,
        title=item.title,
        text=chunk.body,
        url=item.url,
        page_id=None,
        whiteboard_id=None,
        source_type=item.source_type,
        item_type=item.item_type,
        level_rank=item.level_rank,
        origin=item.origin,
        verified=item.verified,
        occurred_at=item.occurred_at,
        score=1.0,
    )
    return AskSource(number, passage)


async def add_answers(context: SampleContext) -> None:
    session = context.session
    owner = context.principal(OWNER)
    for conversation in context.data["answers"]["conversations"]:
        conversation_id, first = None, None
        for turn in conversation["turns"]:
            sources = [
                await _source(context, number, key)
                for number, key in enumerate(turn["sources"], start=1)
            ]
            result = AskResult(
                "answered",
                turn["question"],
                turn["question"],
                turn["answer"].strip(),
                sources,
                item_ids=tuple(source.passage.item_id for source in sources),
                workspace_id=context.workspace.id,
                level_rank=max(source.passage.level_rank for source in sources),
            )
            saved, recorded = await conversations.record(
                session,
                owner,
                conversation_id=conversation_id,
                workspace_id=context.workspace.id,
                project_id=None,
                mode="answer",
                result=result,
            )
            conversation_id = saved.id
            asked = context.when(turn["days_ago"], turn.get("at"))
            await session.execute(
                update(AskTurn).where(AskTurn.id == recorded.id).values(created_at=asked)
            )
            first = first or asked
        await session.execute(
            update(AskConversation)
            .where(AskConversation.id == conversation_id)
            .values(created_at=first, updated_at=asked)
        )
