"""The people of a sample workspace created without demo accounts.

A sample asked for from the web app has its owner and nobody else, which leaves
people pickers, mentions, authorship and conversations empty. The personas of the
company (``MEMBERSHIPS``) join it as fictional members: real accounts, so that
every domain treats them as people, but with **no credentials**: no password, no
identity provider, an address on a reserved domain that never receives mail. Nobody
can sign in as them; credentials belong to ``syna demo seed`` alone.

Their accounts belong to the workspace and go with it when it is removed.
"""

import re
import uuid
from collections.abc import Iterable

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth.models import User, UserKind
from syna.sample.content import MEMBERSHIPS
from syna.workspaces.models import WorkspaceMember

EMAIL_DOMAIN = "sample.example"
# The addresses of the demo accounts: their personas are people of the sample too.
_DEMO_EMAIL = re.compile(r"(?P<persona>[a-z]+)@demo\.example")
_SAMPLE_EMAIL = re.compile(rf"(?P<persona>[a-z]+)\.[0-9a-f]{{32}}@{re.escape(EMAIL_DOMAIN)}")


def email_of(persona: str, workspace_id: uuid.UUID) -> str:
    return f"{persona}.{workspace_id.hex}@{EMAIL_DOMAIN}"


async def add_people(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    names: dict[str, str],
    language: str,
    personas: Iterable[str] = tuple(MEMBERSHIPS),
) -> dict[str, uuid.UUID]:
    """Create the fictional accounts of the personas, without credentials.

    ``names`` maps each persona to the name of its person in the company data.
    The accounts are not yet members: ``syna.sample.structure`` makes them so.
    """
    people: dict[str, uuid.UUID] = {}
    for persona in personas:
        user = User(
            email=email_of(persona, workspace_id),
            name=names[persona],
            kind=UserKind.PERSON,
            password_hash=None,
            language=language,
        )
        session.add(user)
        await session.flush()
        await events.emit(
            session,
            "user.create",
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
            metadata={"email": user.email, "provider": "sample"},
        )
        people[persona] = user.id
    return people


async def members_of(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """The members of a workspace that play a persona: the demo accounts and the fictional ones."""
    rows = await session.execute(
        select(User.email, User.id)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace_id)
    )
    found: dict[str, uuid.UUID] = {}
    for email, user_id in rows:
        match = _SAMPLE_EMAIL.fullmatch(email) or _DEMO_EMAIL.fullmatch(email)
        if match and match["persona"] in MEMBERSHIPS:
            found[match["persona"]] = user_id
    return found


async def remove_people(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Delete the fictional accounts of a workspace (never the demo accounts)."""
    await session.execute(
        delete(User).where(
            User.email.in_([email_of(persona, workspace_id) for persona in MEMBERSHIPS]),
            User.password_hash.is_(None),
            User.kind == UserKind.PERSON,
        )
    )
