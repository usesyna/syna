"""Comment threads of the sample company, through the comments service.

A thread with a ``quote`` is anchored to that passage of its page: the passage
gets the ``commentAnchor`` mark with the thread's id, as the editor would write
it, before the thread is opened (``syna.pages.document``, "Comment anchors").
"""

import re
import uuid
from datetime import timedelta
from typing import Any

from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from sqlalchemy import select

from syna.comments import service as comments
from syna.comments.models import Comment
from syna.comments.schemas import CommentWrite
from syna.pages import document
from syna.pages import service as pages
from syna.pages.models import Page
from syna.sample.content import SampleContext

type Json = dict[str, Any]

_MENTION = re.compile(r"\{\{mention:([a-z]+)\}\}")


def _body(context: SampleContext, text: str) -> list[Json]:
    """Plain text with ``{{mention:<persona>}}`` markers, as comment nodes."""
    nodes: list[Json] = []
    position = 0
    for match in _MENTION.finditer(text):
        if match.start() > position:
            nodes.append({"type": "text", "text": text[position : match.start()]})
        nodes.append(
            {"type": "userMention", "attrs": {"userId": str(context.user(match.group(1)))}}
        )
        position = match.end()
    if position < len(text):
        nodes.append({"type": "text", "text": text[position:]})
    return CommentWrite.model_validate({"body": nodes}).model_dump(mode="json")["body"]


def _texts(node: XmlElement | XmlFragment) -> list[XmlText]:
    found = []
    for child in node.children:
        if isinstance(child, XmlText):
            found.append(child)
        elif isinstance(child, XmlElement):
            found += _texts(child)
    return found


def _mark(doc: Doc, quote: str, thread_id: uuid.UUID) -> None:
    for text in _texts(doc.get(document.FRAGMENT, type=XmlFragment)):
        plain = "".join(chunk for chunk, *_ in text.diff() if isinstance(chunk, str))
        start = plain.find(quote)
        if start >= 0:
            anchor = {
                document.anchor_key(str(thread_id)): {document.ANCHOR_ATTRIBUTE: str(thread_id)}
            }
            with doc.transaction():
                text.format(start, start + len(quote), anchor)
            return
    raise ValueError(f"The quote {quote!r} is not in the page")


async def _anchor(
    context: SampleContext, page_id: uuid.UUID, quote: str, thread_id: uuid.UUID
) -> None:
    """Mark the quoted passage. Not an edit of the commenter: the page keeps its last editor."""
    state, editor_id = (
        await context.session.execute(
            select(Page.state, Page.updated_by_id).where(Page.id == page_id)
        )
    ).one()
    doc = document.load(state)
    _mark(doc, quote, thread_id)
    text, snapshot = document.derive(doc)
    await pages.store_content(
        context.session,
        page_id,
        state=doc.get_update(),
        text=text,
        snapshot=snapshot,
        editor_id=editor_id,
    )


async def add_comments(context: SampleContext) -> None:
    session = context.session
    for spec in context.data["comments"]["threads"]:
        page_id = context.pages[spec["page"]]
        persona = spec["by"]
        thread_id = uuid.uuid4()
        quote = spec.get("quote")
        if quote:
            await _anchor(context, page_id, quote, thread_id)
        target = await comments.get_target(
            session, context.principal(persona), "page", page_id, lock=True
        )
        thread, _ = await comments.create_thread(
            session,
            context.principal(persona),
            target,
            body=_body(context, spec["text"]),
            quote=quote,
            thread_id=thread_id,
        )
        moments = [context.when(spec["days_ago"])]
        for reply in spec.get("replies", []):
            author = context.principal(reply["by"])
            await comments.reply(
                session,
                author,
                thread,
                # The target as each author reaches it: their role decides what they may do.
                await comments.get_target(session, author, "page", page_id),
                _body(context, reply["text"]),
            )
            # A minute apart at least, so that the order stays the order of the data.
            moments.append(context.when(reply["days_ago"]) + timedelta(minutes=len(moments)))
        if spec.get("resolved_by"):
            resolver = context.principal(spec["resolved_by"])
            await comments.set_resolved(
                session,
                resolver,
                thread,
                await comments.get_target(session, resolver, "page", page_id),
                True,
            )
            thread.resolved_at = moments[-1]
        # When it was written, in the order of the data.
        written = await session.scalars(
            select(Comment).where(Comment.thread_id == thread.id).order_by(Comment.created_at)
        )
        for comment, moment in zip(written, moments, strict=True):
            comment.created_at = moment
        thread.created_at, thread.last_activity_at = moments[0], moments[-1]
        await session.flush()
