"""The ``give_feedback`` tool: an agent tells the instance admin what it missed.

A report is stored in its own table (:class:`~syna.mcp.models.McpFeedback`) with the id of the
token that made it, never its value. It is read by the instance admin only, as untrusted text,
and never goes to memory, search, chat, automations or a model. Any token may send one,
read-only tokens included, since it changes nothing of the knowledge; a token sends a limited
number a day.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from pydantic import Field, StringConstraints
from sqlalchemy import func, select

from syna import events
from syna.mcp.models import FeedbackKind, McpFeedback
from syna.mcp.tools import Arguments, Call, Outcome, ToolError, still_authorized, tool

# Reports one token may send in a day.
FEEDBACK_PER_DAY = 20
MAX_TEXT = 2000

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TEXT)]


class GiveFeedback(Arguments):
    kind: FeedbackKind = Field(
        description=(
            "missing_tool: a tool you needed does not exist. bug: a tool failed or did not do "
            "what its description says. unclear_instructions: the tool descriptions or "
            "instructions were not clear enough. other: anything else about this server."
        )
    )
    tool: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = Field(default=None, description="The tool the report is about, if there is one.")
    description: Text = Field(
        description="What is missing or wrong, in general terms. At most 2000 characters."
    )
    attempt: Text | None = Field(
        default=None, description="What you were trying to do when you ran into it."
    )


@tool(
    "give_feedback",
    GiveFeedback,
    target="feedback",
    description=(
        "Tell the people who run this Syna that a tool you need is missing, that a tool does "
        "not behave as described or that the instructions were unclear. Say what you wanted to "
        "do and what stopped you. Do not paste workspace content into it: no page text, "
        "titles, names, values or messages, only a description of the problem in general "
        "terms. It is read by the instance administrator and nobody else, you get no answer, "
        "and a token may send 20 a day. Works with read-only tokens."
    ),
)
async def give_feedback(call: Call, args: GiveFeedback) -> Outcome:
    # The token is checked and locked first: a revoked token leaves nothing behind.
    await still_authorized(call, writes=True)
    token_id = call.principal.token_id
    if token_id is not None:
        # One report at a time per token, so that the count below cannot be crossed.
        await call.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(str(token_id), 0)))
        )
        sent = await call.session.scalar(
            select(func.count())
            .select_from(McpFeedback)
            .where(
                McpFeedback.token_id == token_id,
                McpFeedback.created_at > datetime.now(UTC) - timedelta(days=1),
            )
        )
        if (sent or 0) >= FEEDBACK_PER_DAY:
            raise ToolError(
                "feedback.rate_limited",
                f"A token may send {FEEDBACK_PER_DAY} reports a day: try again tomorrow.",
            )
    report = McpFeedback(
        kind=args.kind,
        tool=args.tool,
        description=args.description,
        attempt=args.attempt,
        token_id=token_id,
        user_id=call.principal.user_id,
        client_name=call.client_name,
    )
    call.session.add(report)
    await call.session.flush()
    await events.emit(
        call.session,
        "mcp.feedback",
        target_type="feedback",
        target_id=report.id,
        metadata={"client_name": call.client_name},
    )
    return Outcome(
        {"feedback": {"id": report.id, "received": True}},
        "Thank you: your report was saved for the instance administrator. "
        "There is no answer to wait for.",
    )
