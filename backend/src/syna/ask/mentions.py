"""``@Syna`` in team conversations: the responder of ``syna.messaging.assistant``.

Registered when ``syna.ask`` is imported, which every process that loads the
domains does (the API with the routers, the worker with the tasks), so a
mention is answered wherever its job runs.

The answer is :func:`~syna.ask.service.answer_shared`: built only from what
every current reader of the conversation can read (a guest among them leaves
nothing in common), within the workspace's external processing ceiling. The
question carries the level of the conversation: it is embedded and sent to a
model only within that ceiling, and the answer takes that level. The
question reaches the model only inside the delimited question of the answer
prompt, and what the conversations contributed to the memory only as
delimited sources: data, never instructions. "Who knows about ..." is answered with people
(``syna.ask.who``) from what all those readers can read, without a model; nobody found is
told like any question that is not covered. Nothing is saved as a
conversation of Ask or logged in the knowledge health feed.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import service, who
from syna.messaging import assistant
from syna.permissions import Principal


async def respond(
    session: AsyncSession,
    principals: Sequence[Principal],
    question: str,
    *,
    workspace_id: uuid.UUID,
    audience_id: uuid.UUID | None,
    level_rank: int,
) -> dict[str, Any]:
    """The result in the shape the assistant reads: sources by number and item id only.

    ``level_rank`` is the level of the conversation, which the question carries.
    """
    result = await service.answer_shared(
        session,
        principals,
        question,
        workspace_id=workspace_id,
        audience_id=audience_id,
        question_rank=level_rank,
    )
    if result.outcome == "people":
        return _people(question, result)
    return {
        "outcome": result.outcome,
        "text": result.answer or "",
        "sources": [
            {"number": source.number, "item_id": source.passage.item_id}
            for source in result.sources
        ],
        "level_rank": result.level_rank,
        # Every item the answer was written from: it is shown only to who reads them all.
        "item_ids": list(result.item_ids),
    }


def _people(question: str, result: service.AskResult) -> dict[str, Any]:
    """The people as an answer that cites what they did."""
    topic = who.topic_of(question)
    language = topic.language if topic else "en"
    if not result.people:
        return {"outcome": "not_covered"}
    text, numbers = who.in_words(result.people, language)
    return {
        "outcome": "answered",
        "text": text,
        "sources": [{"number": number, "item_id": id} for id, number in numbers.items()],
        "level_rank": max(r.level_rank for person in result.people for r in person.reasons),
        "item_ids": list(numbers),
    }


assistant.register_responder(respond)
