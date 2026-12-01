"""Private iCalendar subscriptions to a person's dated assignments."""

import hmac
import re
import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import weblinks
from syna.auth.models import User
from syna.auth.principal import SessionPrincipalDep, principal_of_user
from syna.databases.assigned import (
    assigned_query,
    assignment_date,
    assignment_status_name,
    parse_assignment_date,
)
from syna.databases.models import CalendarFeed
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.pages.models import Page
from syna.permissions import access_scope_cte
from syna.security import hash_token, new_token
from syna.sharing.router import PUBLIC_HEADERS, Public, _gone
from syna.workspaces.models import Project, Workspace

router = APIRouter(tags=["calendar"])
MANAGE = "/me/calendar"
PUBLIC = "/public/calendar/{secret}.ics"


class FeedState(BaseModel):
    active: bool
    url: str | None = None
    generation: str | None = None


@router.get(MANAGE)
async def my_calendar_feed(
    session: SessionDep, principal: SessionPrincipalDep, response: Response
) -> FeedState:
    response.headers.update(PUBLIC_HEADERS)
    created_at = await session.scalar(
        select(CalendarFeed.created_at).where(CalendarFeed.user_id == principal.user_id)
    )
    if created_at is None:
        return FeedState(active=False)
    return FeedState(active=True, generation=created_at.isoformat())


def _issued(secret: str, created_at: datetime) -> FeedState:
    return FeedState(
        active=True,
        url=weblinks.absolute("/api/v1" + PUBLIC.format(secret=secret)),
        generation=created_at.isoformat(),
    )


async def _lock_active_user(session: AsyncSession, user_id: uuid.UUID) -> None:
    stmt = select(User.id).where(User.id == user_id, User.is_active).with_for_update(read=True)
    if await session.scalar(stmt) is None:
        raise _gone()


@router.post(MANAGE, status_code=201, responses=responses(404, 409))
async def create_calendar_feed(
    session: SessionDep, principal: SessionPrincipalDep, response: Response
) -> FeedState:
    await _lock_active_user(session, principal.user_id)
    secret = new_token()
    created_at = await session.scalar(
        insert(CalendarFeed)
        .values(user_id=principal.user_id, secret_hash=hash_token(secret))
        .on_conflict_do_nothing(index_elements=[CalendarFeed.user_id])
        .returning(CalendarFeed.created_at)
    )
    if created_at is None:
        raise ApiError(409, "calendar.already_active", "Calendar link already exists")
    await session.commit()
    response.headers.update(PUBLIC_HEADERS)
    return _issued(secret, created_at)


@router.post(MANAGE + "/regenerate", responses=responses(404))
async def regenerate_calendar_feed(
    session: SessionDep, principal: SessionPrincipalDep, response: Response
) -> FeedState:
    await _lock_active_user(session, principal.user_id)
    secret = new_token()
    created_at = await session.scalar(
        update(CalendarFeed)
        .where(CalendarFeed.user_id == principal.user_id)
        .values(secret_hash=hash_token(secret), created_at=datetime.now(UTC))
        .returning(CalendarFeed.created_at)
    )
    if created_at is None:
        raise _gone()
    await session.commit()
    response.headers.update(PUBLIC_HEADERS)
    return _issued(secret, created_at)


@router.delete(MANAGE)
async def revoke_calendar_feed(
    session: SessionDep, principal: SessionPrincipalDep, response: Response
) -> FeedState:
    await session.execute(delete(CalendarFeed).where(CalendarFeed.user_id == principal.user_id))
    await session.commit()
    response.headers.update(PUBLIC_HEADERS)
    return FeedState(active=False)


def _escape(value: str) -> str:
    return (
        re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)
        .replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def _fold(line: str) -> str:
    """Fold at 75 octets, keeping each UTF-8 code point on one physical line."""
    chunks = []
    size = 0
    start = 0
    for i, char in enumerate(line):
        width = len(char.encode())
        if size + width > 75:
            chunks.append(line[start:i])
            start, size = i, 1
        size += width
    chunks.append(line[start:])
    return "\r\n ".join(chunks)


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _dates(value: object) -> list[str]:
    if not isinstance(value, dict):
        return []
    start = parse_assignment_date(value.get("start"))
    if start is None:
        return []
    end = parse_assignment_date(value.get("end"))
    if isinstance(start, datetime):
        lines = ["DTSTART:" + _utc(start)]
        if isinstance(end, datetime) and end > start:
            lines.append("DTEND:" + _utc(end))
        return lines
    lines = ["DTSTART;VALUE=DATE:" + start.isoformat().replace("-", "")]
    if value.get("end") is None:
        end = start
    if end is not None and not isinstance(end, datetime) and start <= end < date.max:
        lines.append("DTEND;VALUE=DATE:" + (end + timedelta(days=1)).strftime("%Y%m%d"))
    elif end == date.max and start < end:
        lines.append(f"DURATION:P{(end - start).days + 1}D")
    return lines


@router.get(
    PUBLIC,
    dependencies=[Public],
    response_class=Response,
    responses={200: {"content": {"text/calendar": {}}}, **responses(404, 429)},
)
async def read_calendar_feed(secret: str, session: SessionDep) -> Response:
    digest = hash_token(secret)
    feed = await session.scalar(
        select(CalendarFeed)
        .join(User, User.id == CalendarFeed.user_id)
        .where(CalendarFeed.secret_hash == digest, User.is_active)
        .with_for_update(read=True)
    )
    if feed is None or not hmac.compare_digest(feed.secret_hash, digest):
        raise _gone()
    principal = await principal_of_user(session, feed.user_id, include_active_sessions=True)
    due = assignment_date()
    stmt = (
        assigned_query(principal, access_scope_cte(principal))
        .join(Workspace, Workspace.id == Page.workspace_id)
        .where(due["start"].astext.regexp_match(r"^\d{4}-\d{2}-\d{2}(T|$)"))
        .with_only_columns(
            Page.id,
            Page.title,
            Page.updated_at,
            Workspace.slug,
            Project.slug,
            due,
            assignment_status_name(),
        )
    )
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Syna//Assigned tasks//EN"]
    for row_id, title, updated, workspace, project, value, status_name in await session.execute(
        stmt
    ):
        dates = _dates(value)
        if not dates:
            continue
        lines.extend(
            (
                "BEGIN:VEVENT",
                f"UID:{row_id}@syna",
                "DTSTAMP:" + _utc(updated),
                *dates,
                "SUMMARY:" + _escape(title),
                "URL:" + weblinks.absolute(weblinks.page(workspace, project, row_id)),
                "STATUS:CONFIRMED",
            )
        )
        if status_name:
            lines.append("X-SYNA-STATUS:" + _escape(status_name))
        lines.append("END:VEVENT")
    if "BEGIN:VEVENT" not in lines:
        lines.extend(
            (
                "BEGIN:VTIMEZONE",
                "TZID:UTC",
                "BEGIN:STANDARD",
                "DTSTART:19700101T000000",
                "TZOFFSETFROM:+0000",
                "TZOFFSETTO:+0000",
                "TZNAME:UTC",
                "END:STANDARD",
                "END:VTIMEZONE",
            )
        )
    lines.append("END:VCALENDAR")
    return Response(
        "\r\n".join(map(_fold, lines)) + "\r\n", media_type="text/calendar", headers=PUBLIC_HEADERS
    )
