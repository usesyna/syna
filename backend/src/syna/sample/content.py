"""The data of the sample company and what every contribution receives to load it."""

import re
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.errors import ApiError
from syna.permissions import Principal, ProjectAccess
from syna.workspaces.models import Role, Workspace

DATA_DIR = Path(__file__).parent / "data"
LANGUAGES = ("en", "it")
OWNER = "admin"

type Json = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Membership:
    """What a persona is given in the sample company, besides its owner."""

    role: Role
    clearance_rank: int
    # Project key to the role that replaces the workspace role inside that project.
    projects: dict[str, Role] = field(default_factory=dict)


# Ranks of the default levels: Public 0, Internal 10, Restricted 20, Confidential 30.
MEMBERSHIPS = {
    "writer": Membership(Role.EDITOR, 20),
    "reader": Membership(Role.VIEWER, 10),
    "support": Membership(Role.VIEWER, 10, {"support": Role.EDITOR}),
}


@cache
def load(language: str) -> dict[str, Any]:
    """Every file of a language, keyed by its name without extension."""
    if language not in LANGUAGES:
        raise ValueError(f"No sample content in {language!r}")
    return {
        path.stem: yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in sorted((DATA_DIR / language).glob("*.yaml"))
    }


@dataclass
class SampleContext:
    """What a contribution needs: the session, the workspace, its data and what exists so far.

    ``people`` maps every persona key of the data to an account: in a sample
    created for one person, all personas are that person. ``items``,
    ``pages`` and ``projects`` map the keys used in the data to the ids of what
    was created, so that a later contribution can cite or link it.
    """

    session: AsyncSession
    workspace: Workspace
    language: str
    data: dict[str, Any]
    people: dict[str, uuid.UUID]
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    projects: dict[str, uuid.UUID] = field(default_factory=dict)
    items: dict[str, uuid.UUID] = field(default_factory=dict)
    pages: dict[str, uuid.UUID] = field(default_factory=dict)
    # What the newer parts added, ``"<kind>:<key>"`` to id: saved with the sample, so that
    # each is added once (see :func:`once`).
    parts: dict[str, str] = field(default_factory=dict)
    # Adding to a workspace that exists: a part that cannot be made is skipped, not fatal.
    topup: bool = False
    # What :func:`once` did, for the summary of a top-up: (outcome, kind, title, reason).
    report: list[tuple[str, str, str, str]] = field(default_factory=list)

    def user(self, persona: str) -> uuid.UUID:
        return self.people.get(persona) or self.people[OWNER]

    def principal(self, persona: str) -> Principal:
        return Principal(user_id=self.user(persona))

    async def access(
        self, persona: str, project: str, minimum: Role = Role.EDITOR
    ) -> ProjectAccess:
        return await permissions.require_project_access(
            self.session, self.principal(persona), self.projects[project], minimum
        )

    def known(self, key: str) -> uuid.UUID | None:
        found = self.parts.get(key)
        return uuid.UUID(found) if found else None

    def missing(
        self, *, projects: Iterable[str] = (), pages: Iterable[str | None] = ()
    ) -> list[str]:
        """Projects and pages of the data this workspace lacks (renamed or removed)."""
        return [
            *(key for key in projects if key not in self.projects),
            *(key for key in pages if key and key not in self.pages),
        ]

    def when(self, days_ago: float, at: str | None = None) -> datetime:
        """A moment ``days_ago`` days before now, at a time of day when one is given."""
        moment = self.now - timedelta(days=days_ago)
        if at is not None:
            hour, minute = (int(part) for part in at.split(":"))
            moment = datetime.combine(moment.date(), time(hour, minute), UTC)
        return moment


async def once(
    context: SampleContext,
    key: str,
    kind: str,
    title: str,
    build: Callable[[], Awaitable[uuid.UUID]],
    *,
    projects: Iterable[str] = (),
    pages: Iterable[str | None] = (),
) -> uuid.UUID | None:
    """Make a part of the sample unless it was made before; returns its id.

    ``key`` is saved with the id that ``build`` returns, so a second run (a
    top-up) finds it and does nothing, even when a person renamed or removed what
    it made. In a top-up a part whose projects or pages are gone, or that the
    people of the workspace may no longer make (an ``ApiError``), is skipped with
    the reason, and what it had begun is undone; when the sample is first
    filled, any failure is a failure.
    """
    found = context.known(key)
    if found is not None:
        context.report.append(("exists", kind, title, ""))
        return found
    if absent := context.missing(projects=projects, pages=pages):
        context.report.append(("skipped", kind, title, f"not found: {', '.join(absent)}"))
        return None
    if not context.topup:
        made = await build()
    else:
        before = dict(context.parts)
        try:
            async with context.session.begin_nested():
                made = await build()
        except ApiError as error:
            context.parts = before  # What it had made is undone, and so is its record.
            context.report.append(("skipped", kind, title, error.detail))
            return None
    context.parts[key] = str(made)
    context.report.append(("added", kind, title, ""))
    return made


# --- References inside page text --------------------------------------------

# ``{{cite:<item key>}}`` and ``{{page:<page key>}}`` in the Markdown of a page.
_REFERENCE = re.compile(r"\{\{(cite|page):([a-z0-9-]+)\}\}")


def with_references(
    content: Json, items: dict[str, uuid.UUID], pages: dict[str, uuid.UUID]
) -> Json:
    """Replace the reference markers of a page document with citation and mention nodes."""
    nodes = content.get("content")
    if not nodes:
        return content
    resolved: list[Json] = []
    for node in nodes:
        if node.get("type") == "text" and _REFERENCE.search(node["text"]):
            resolved.extend(_split(node, items, pages))
        else:
            resolved.append(with_references(node, items, pages))
    return {**content, "content": resolved}


def _split(node: Json, items: dict[str, uuid.UUID], pages: dict[str, uuid.UUID]) -> list[Json]:
    parts: list[Json] = []
    text, position = node["text"], 0
    for match in _REFERENCE.finditer(text):
        if match.start() > position:
            parts.append({**node, "text": text[position : match.start()]})
        kind, key = match.groups()
        if kind == "cite":
            parts.append({"type": "memoryCitation", "attrs": {"itemId": str(items[key])}})
        else:
            parts.append({"type": "pageMention", "attrs": {"pageId": str(pages[key])}})
        position = match.end()
    if position < len(text):
        parts.append({**node, "text": text[position:]})
    return parts
