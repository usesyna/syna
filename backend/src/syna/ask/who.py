"""Who to ask about something: up to three people, each with why, from what the asker reads.

"Who knows about customs?" is answered by looking for the topic with the eyes of whoever asks
and then at who decided, answers for, verified or wrote what was found. No model is called and
nothing is embedded: the topic is searched by its words, on this server.

What it never does
------------------
* It never tells of what it leaves out. Someone who only wrote what the asker cannot read, is
  suspended, left or asked not to be suggested is simply not there, and nobody at all is always
  told with the same words. Nor is anyone suggested for a source they do not read any longer.
* Nothing restricted to some people counts, not even for those who read it: direct and private
  conversations, private pages, rows and databases kept for some people. Mails do not either.
* An external person is told only of the people they may know of (``syna.workspaces.people``),
  and is suggested only for what they did in their projects, never for what they say of
  themselves.
* There is no score, count or list of skills, and nothing is stored: a turn of Ask keeps the
  question alone. What someone did ranks by what it is (:class:`Did`), never by how much of it
  there is. Agents do not get it at all (:func:`offered`).

It is off until an owner of the workspace turns it on (``WorkspaceSettings.who_knows``). Each
person can leave it, or say what to ask them about (:class:`WhoKnowsPreference`).
"""

import enum
import re
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import exists, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.ask.intent import words
from syna.ask.models import WhoKnowsPreference
from syna.auth.models import User, UserKind
from syna.contradictions import service as contradictions
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import PropertyType
from syna.imports.models import Import
from syna.memory.access import CONVERSATION_SOURCE_TYPE
from syna.memory.models import MemoryItem, MemoryKind, mirrored
from syna.pages.models import Page, PageContributor, PageKind, VerificationState
from syna.pages.verification import state_of
from syna.permissions import Principal
from syna.search import service as search
from syna.search.service import SearchFilters
from syna.search.text import document_vector, fold, question_terms, term_query
from syna.workspaces import people as workspace_people
from syna.workspaces.models import Workspace, WorkspaceMember
from syna.workspaces.settings import get_settings

__all__ = [
    "Did",
    "Person",
    "Reason",
    "Topic",
    "for_asker",
    "for_conversation",
    "in_words",
    "item_ids",
    "offered",
    "preference",
    "set_preference",
    "topic_of",
]

MAX_PEOPLE = 3
MAX_REASONS = 3
# How many passages are looked at for the people behind them.
PASSAGES = 24
MAX_ASK_ABOUT = 200

# --- The question -----------------------------------------------------------------

_BEFORE = (
    r"^(?:(?:ciao|scusa|scusami|per favore|e|ma|allora|sai|sapete|sai dirmi|mi sai dire|dimmi|"
    r"hi|hello|please|and|so|do you know|can you tell me|tell me)\s+)*"
)
# "Who knows if ..." asks something else.
_ELSE_IT = (
    r"(?!\s+(?:se|chi|cosa|che|quale?|quali|quando|dove|perche|quanto|quanta|quanti|quante)\b)"
)
_ELSE_EN = r"(?!\s+(?:if|whether|who|what|which|why|when|where|how much|how many)\b)"
_ITALIAN = (
    r"(?:(?:a|con) chi\s+(?:(?:mi|ci|si)\s+)?"
    r"(?:(?:posso|possiamo|devo|dobbiamo|potrei|potremmo|dovrei|dovremmo|conviene|si puo)\s+)?"
    r"(?:chiedo|chiedere|chiediamo|domando|domandare|rivolgo|rivolgermi|rivolgerci|rivolgersi|"
    r"parlo|parlare|parliamo|parlarne)|"
    r"(?:chi|(?:c'e )?qualcuno che)\s+(?:ne\s+)?(?:"
    rf"sa(?:\s+qualcosa)?{_ELSE_IT}|conosce(?:\s+bene)?|capisce|si intende|s'intende|se ne intende|"
    r"e (?:l'|un |una |un')?espert[oa]|ha esperienza|"
    r"mi (?:puo|sa|potrebbe) (?:aiutare|dare una mano|spiegare)|"
    r"(?:puo|potrebbe) (?:aiutarmi|darmi una mano|spiegarmi)))"
)
_ENGLISH = (
    r"(?:whom?\s+(?:else\s+)?(?:(?:can|could|should|do|would|must)\s+(?:i|we)\s+"
    r"(?:ask|talk to|talk with|speak to|speak with|contact|turn to|go to)|to ask|"
    rf"knows(?:\s+(?:something|anything|a lot|more|most|best))?{_ELSE_EN}|understands|"
    r"is (?:the |our |an )?expert|are (?:the |our )?experts|has experience|"
    r"(?:can|could) help (?:me|us))|"
    rf"(?:does )?any(?:one|body)(?: who)? knows?(?:\s+(?:something|anything))?{_ELSE_EN})"
)
_ASKED = {"it": _ITALIAN, "en": _ENGLISH}
_FIRST = {lang: re.compile(rf"{_BEFORE}{asked}\b") for lang, asked in _ASKED.items()}
# "About the contracts, who should I ask?"
_LAST = {lang: re.compile(rf"\b{asked}\s*$") for lang, asked in _ASKED.items()}


@dataclass(frozen=True, slots=True)
class Topic:
    """What a question asks who knows about, and its language."""

    text: str
    language: str


def topic_of(question: str) -> Topic | None:
    """What the question asks who knows about, in English or Italian; None when it asks
    something else, or names no topic."""
    asked = words(question, r"[,!:;?]|\.(?=\s|$)").replace("who's", "who is")
    for language in _ASKED:
        if found := _FIRST[language].match(asked) or _LAST[language].search(asked):
            text = f"{asked[: found.start()]} {asked[found.end() :]}".strip()
            return Topic(text, language) if question_terms(text).terms else None
    return None


def offered(principal: Principal | None, workspace: Workspace) -> bool:
    """Whether the workspace answers who knows what, and to this caller: never to an agent or
    a bot, which could ask about everything and keep the answers."""
    if principal is not None and (principal.is_bot or principal.agent_account_id is not None):
        return False
    return get_settings(workspace).who_knows


# --- The people -------------------------------------------------------------------


class Did(enum.StrEnum):
    """What someone did with a source, what makes them more likely to know first."""

    DECIDED = "decided"
    ANSWERS_FOR = "answers_for"
    VERIFIED = "verified"
    WROTE = "wrote"
    ADDED = "added"
    TOOK_PART = "took_part"


_ORDER = {did: float(position) for position, did in enumerate(Did)}
# Who says to be asked about it comes after who decided.
_SAYS = _ORDER[Did.DECIDED] + 0.5

# The names of the person property that says who decided (the "decisions-log" preset and the
# usual ones), folded.
_DECIDERS = frozenset(
    {"decision maker", "decided by", "chi decide", "chi ha deciso", "deciso da", "decisore"}
)
# Imported documents whose author is known by e-mail address. Not mails nor calendars.
_DOCUMENT_SOURCES = ("google_drive",)


@dataclass(frozen=True, slots=True)
class Reason:
    did: Did
    item_id: uuid.UUID
    title: str | None
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    page_id: uuid.UUID | None = None
    whiteboard_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Person:
    user_id: uuid.UUID
    name: str
    avatar_url: str | None
    reasons: tuple[Reason, ...]
    # What they asked to be asked about, in their words, when it is what is asked.
    ask_about: str | None = None


@dataclass(slots=True)
class _Known:
    """What is known of a person while the answer is put together."""

    # The strongest thing they did with each source.
    did: dict[uuid.UUID, Did] = field(default_factory=dict)
    ask_about: str | None = None


def item_ids(people: Iterable[Person]) -> tuple[uuid.UUID, ...]:
    """Every source the people are suggested for."""
    return tuple(dict.fromkeys(reason.item_id for person in people for reason in person.reasons))


async def for_asker(
    session: AsyncSession,
    principal: Principal,
    topic: Topic,
    workspaces: Sequence[Workspace],
    *,
    project_ids: Sequence[uuid.UUID] | None = None,
    filters: SearchFilters,
) -> list[Person]:
    """Who to ask about ``topic``, from what ``principal`` reads in ``workspaces``; never
    themselves."""
    ids = [workspace.id for workspace in workspaces]
    found = await search.retrieve(
        session,
        principal,
        topic.text,
        workspace_ids=ids,
        project_ids=project_ids,
        filters=replace(filters, unrestricted_audience=True),
        k=PASSAGES,
        within_ceiling=False,
        rank_verified=True,
        lexical_only=True,
    )

    items = list(dict.fromkeys(passage.item_id for passage in found))
    # What people say of themselves belongs to no project: not for a question, a token or a
    # member limited to some.
    whole = (
        project_ids is None
        and principal.project_ids is None
        and filters == SearchFilters()
        and not await session.scalar(
            select(
                exists().where(
                    WorkspaceMember.user_id == principal.user_id,
                    WorkspaceMember.workspace_id.in_(ids),
                    or_(WorkspaceMember.all_projects.is_(False), WorkspaceMember.is_external),
                )
            )
        )
    )
    return await _people(
        session,
        items,
        [principal],
        workspaces=ids,
        says=question_terms(topic.text).terms if whole else [],
        but=principal.user_id,
    )


async def for_conversation(
    session: AsyncSession, principals: Sequence[Principal], topic: Topic, workspace: Workspace
) -> list[Person]:
    """Who to ask about ``topic``, from what every one of ``principals`` reads."""
    found = await search.retrieve_shared(
        session,
        principals,
        topic.text,
        workspace_id=workspace.id,
        k=PASSAGES,
        within_ceiling=False,
        rank_verified=True,
        lexical_only=True,
    )

    items = list(dict.fromkeys(passage.item_id for passage in found))
    return await _people(session, items, principals, workspaces=[workspace.id])


async def _people(
    session: AsyncSession,
    found: list[uuid.UUID],
    readers: Sequence[Principal],
    *,
    workspaces: Sequence[uuid.UUID],
    says: Sequence[Any] = (),
    but: uuid.UUID | None = None,
) -> list[Person]:
    items = await _items(session, found)
    known: dict[tuple[uuid.UUID, uuid.UUID], _Known] = defaultdict(_Known)
    async for user_id, item_id, did in _doings(session, items, readers):
        if item_id not in items:
            continue
        mine = known[items[item_id].workspace_id, user_id].did
        if item_id not in mine or _ORDER[did] < _ORDER[mine[item_id]]:
            mine[item_id] = did
    await _forget_unread(session, items, known)
    for workspace_id in workspaces if says else ():
        preferences = await session.execute(
            select(WhoKnowsPreference.user_id, WhoKnowsPreference.ask_about).where(
                WhoKnowsPreference.workspace_id == workspace_id,
                WhoKnowsPreference.ask_about != "",
                WhoKnowsPreference.user_id.not_in(
                    select(WorkspaceMember.user_id).where(
                        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.is_external
                    )
                ),
                or_(
                    *(
                        document_vector(literal(""), WhoKnowsPreference.ask_about).op("@@")(
                            term_query(term)
                        )
                        for term in says
                    )
                ),
            )
        )
        for user_id, text in preferences:
            known[workspace_id, user_id].ask_about = text

    people = await _suggestible(session, known.keys(), but, readers)
    places = {item_id: place for place, item_id in enumerate(found)}
    merged: dict[uuid.UUID, _Known] = defaultdict(_Known)
    for (workspace_id, user_id), entry in known.items():
        if (workspace_id, user_id) in people and (entry.did or entry.ask_about):
            merged[user_id].did |= entry.did
            merged[user_id].ask_about = merged[user_id].ask_about or entry.ask_about

    def place(did: Did, item_id: uuid.UUID) -> tuple[float, int]:
        return _ORDER[did], places[item_id]

    def first(user_id: uuid.UUID) -> tuple[float, int, str]:
        entry = merged[user_id]
        best = [place(did, item_id) for item_id, did in entry.did.items()]
        if entry.ask_about:
            best.append((_SAYS, 0))
        return *min(best), fold(names[user_id].name)

    names = {user.id: user for user in people.values()}
    return [
        Person(
            user_id,
            names[user_id].name,
            names[user_id].avatar_url,
            tuple(
                _reason(did, items[item_id])
                for item_id, did in sorted(
                    merged[user_id].did.items(), key=lambda entry: place(entry[1], entry[0])
                )[:MAX_REASONS]
            ),
            merged[user_id].ask_about,
        )
        for user_id in sorted(merged, key=first)[:MAX_PEOPLE]
    ]


def _reason(did: Did, item: Any) -> Reason:
    shown = mirrored(item)
    return Reason(
        did,
        item.id,
        item.title,
        item.workspace_id,
        item.project_id,
        item.level_rank,
        shown.page_id,
        shown.whiteboard_id,
    )


async def _forget_unread(
    session: AsyncSession,
    items: Mapping[uuid.UUID, Any],
    known: Mapping[tuple[uuid.UUID, uuid.UUID], _Known],
) -> None:
    """Nobody is suggested for a source they do not read now, whatever they did with it."""
    places: dict[tuple[uuid.UUID, uuid.UUID, int], list[uuid.UUID]] = defaultdict(list)
    for item in items.values():
        places[item.workspace_id, item.project_id, item.level_rank].append(item.id)
    for (workspace_id, project_id, level_rank), ids in places.items():
        did = {
            user_id: entry.did
            for (its_workspace, user_id), entry in known.items()
            if its_workspace == workspace_id and not entry.did.keys().isdisjoint(ids)
        }
        readers = await permissions.readers_of(
            session, workspace_id, project_id, level_rank, did.keys(), two_step_verified=True
        )
        for user_id in did.keys() - readers:
            for item_id in ids:
                did[user_id].pop(item_id, None)


async def _suggestible(
    session: AsyncSession,
    who: Iterable[tuple[uuid.UUID, uuid.UUID]],
    but: uuid.UUID | None,
    readers: Sequence[Principal],
) -> dict[tuple[uuid.UUID, uuid.UUID], User]:
    """Of these (workspace, person), those who may be suggested: people with access to the
    workspace now, guests aside, whom every reader may know of and who did not ask to be left
    out."""
    by_workspace: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for workspace_id, user_id in who:
        if user_id != but:
            by_workspace[workspace_id].add(user_id)
    found = {}
    for workspace_id, user_ids in by_workspace.items():
        for reader in readers:
            known = await workspace_people.seen(session, reader, workspace_id)
            user_ids = user_ids if known is None else user_ids & known
        members = await permissions.members_with_access(session, workspace_id, user_ids)
        users = await session.scalars(
            select(User).where(
                User.id.in_(members),
                User.kind == UserKind.PERSON,
                ~exists().where(
                    WhoKnowsPreference.workspace_id == workspace_id,
                    WhoKnowsPreference.user_id == User.id,
                    WhoKnowsPreference.suggested.is_(False),
                ),
            )
        )
        found |= {(workspace_id, user.id): user for user in users}
    return found


# --- What they did ----------------------------------------------------------------


async def _items(session: AsyncSession, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Any]:
    # Columns, not entities: an item loaded earlier in the session would keep its old level.
    rows = await session.execute(
        select(
            MemoryItem.id,
            MemoryItem.kind,
            MemoryItem.title,
            MemoryItem.source_type,
            MemoryItem.item_type,
            MemoryItem.external_id,
            MemoryItem.workspace_id,
            MemoryItem.project_id,
            MemoryItem.level_rank,
            MemoryItem.author_user_id,
            MemoryItem.author_external_id,
            MemoryItem.verified,
            MemoryItem.verified_by_id,
        ).where(MemoryItem.id.in_(ids), MemoryItem.audience_id.is_(None))
    )
    return {row.id: row for row in rows}


async def _doings(
    session: AsyncSession, items: Mapping[uuid.UUID, Any], readers: Sequence[Principal]
):
    """Who did what with each item, as (person, item, what)."""
    pages: dict[uuid.UUID, Any] = {}
    emails: dict[str, list[uuid.UUID]] = defaultdict(list)
    for item in items.values():
        page_id = mirrored(item).page_id
        if page_id is not None:
            pages[page_id] = item
        elif item.source_type == CONVERSATION_SOURCE_TYPE:
            # Who started a thread in a channel open to its project.
            if starter := _uuid(item.author_external_id):
                yield starter, item.id, Did.TOOK_PART
        elif item.author_user_id is not None:
            added = item.kind is MemoryKind.SOURCE and item.item_type == "file"
            yield item.author_user_id, item.id, Did.ADDED if added else Did.WROTE
        elif item.source_type in _DOCUMENT_SOURCES and "@" in (item.author_external_id or ""):
            emails[item.author_external_id.lower()].append(item.id)
        if item.kind is MemoryKind.FACT and item.verified and item.verified_by_id is not None:
            yield item.verified_by_id, item.id, Did.VERIFIED
    if emails:
        for user_id, email in await session.execute(
            select(User.id, User.email).where(User.email.in_(emails))
        ):
            for item_id in emails[email]:
                yield user_id, item_id, Did.WROTE
    async for doing in _of_pages(session, pages):
        yield doing
    async for doing in _of_decisions(session, items, readers):
        yield doing


async def _of_pages(session: AsyncSession, items: Mapping[uuid.UUID, Any]):
    pages = await session.scalars(
        select(Page)
        .where(Page.id.in_(items), Page.trashed_at.is_(None), Page.audience_id.is_(None))
        .execution_options(populate_existing=True)
    )
    # The mirror is read, not the page: one moved or raised meanwhile does not count.
    current = {
        page.id: page
        for page in pages
        if page.project_id == items[page.id].project_id
        and page.level_rank <= items[page.id].level_rank
    }
    rows = [page.id for page in current.values() if page.kind is PageKind.ROW]
    for page in current.values():
        item_id = items[page.id].id
        if page.kind is PageKind.HTML and page.created_by_id is not None:
            yield page.created_by_id, item_id, Did.WROTE
        if page.kind is not PageKind.DOC:
            continue
        if page.owner_id is not None:
            yield page.owner_id, item_id, Did.ANSWERS_FOR
        if page.verified_by_id is not None and state_of(page) is VerificationState.VERIFIED:
            yield page.verified_by_id, item_id, Did.VERIFIED
    # Who wrote in it, not who made it: a page may be made empty or by a rule. Who brought in
    # pages written elsewhere is not their author: an import makes all of them in one
    # transaction, so they were made at the very moment of its first page.
    first = aliased(Page)
    imported = exists().where(
        Import.created_by_id == PageContributor.user_id,
        Page.created_by_id == PageContributor.user_id,
        first.id == Import.root_page_id,
        first.created_at == Page.created_at,
    )
    writers = await session.execute(
        select(PageContributor.page_id, PageContributor.user_id)
        .join(Page, Page.id == PageContributor.page_id)
        .where(
            Page.id.in_(current),
            # Written while the page was more confidential: not told to who reads it now.
            PageContributor.level_rank <= Page.level_rank,
            ~imported,
        )
    )
    for page_id, user_id in writers:
        yield user_id, items[page_id].id, Did.WROTE
    decided = await session.execute(
        select(DatabaseRow.id, DatabaseRow.values, Database.properties)
        .join(Database, Database.id == DatabaseRow.database_id)
        .where(DatabaseRow.id.in_(rows), DatabaseRow.public_form_submission.is_(False))
    )
    for row_id, cells, properties in decided:
        for user_id in _deciders(cells, properties):
            yield user_id, items[row_id].id, Did.DECIDED


def _deciders(cells: Mapping[str, Any], properties: Sequence[Mapping[str, Any]]) -> set[uuid.UUID]:
    """The people a row of a register of decisions says decided it, once it is decided."""
    kept = [entry for entry in properties if not entry.get("deleted_at")]
    who = [
        entry["id"]
        for entry in kept
        if entry["type"] == PropertyType.PERSON and fold(entry["name"]).strip() in _DECIDERS
    ]
    for entry in kept if who else ():
        if entry["type"] == PropertyType.STATUS:
            done = {
                option["id"]
                for option in entry.get("config", {}).get("options", [])
                if option.get("group") == "complete"
            }
            if cells.get(entry["id"]) not in done:
                return set()
    people = {_uuid(value) for property_id in who for value in cells.get(property_id) or ()}
    return people - {None}


async def _of_decisions(
    session: AsyncSession, items: Mapping[uuid.UUID, Any], readers: Sequence[Principal]
):
    """Who decided between two sources that said different things: told to who reads both."""
    pairs = await contradictions.deciders(session, readers[0], items.keys())
    if pairs and len(readers) > 1:
        both = await search.readable_now_shared(
            session,
            readers,
            {item_id for pair in pairs for item_id in pair[:2]},
            workspace_id=next(iter(items.values())).workspace_id,
        )
        pairs = [pair for pair in pairs if {*pair[:2]} <= both.keys()]
    for first_id, second_id, user_id in pairs:
        for item_id in {first_id, second_id} & items.keys():
            yield user_id, item_id, Did.DECIDED


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


# --- In a conversation ------------------------------------------------------------

_SAID = {
    "en": {
        Did.DECIDED: "decided",
        Did.ANSWERS_FOR: "answers for",
        Did.VERIFIED: "verified",
        Did.WROTE: "wrote",
        Did.ADDED: "added",
        Did.TOOK_PART: "took part in",
    },
    "it": {
        Did.DECIDED: "ha deciso",
        Did.ANSWERS_FOR: "risponde di",
        Did.VERIFIED: "ha verificato",
        Did.WROTE: "ha scritto",
        Did.ADDED: "ha aggiunto",
        Did.TOOK_PART: "ha partecipato a",
    },
}
_LEAD = {"en": "You could ask:", "it": "Puoi chiedere a:"}
_MARKUP = re.compile(r"[\[\]<>*_`\n]+")


def in_words(people: Sequence[Person], language: str) -> tuple[str, dict[uuid.UUID, int]]:
    """The people as text with numbered citations, and the number of each source."""
    numbers: dict[uuid.UUID, int] = {}
    lines = [_LEAD[language], ""]
    for person in people:
        did = ", ".join(
            f"{_SAID[language][reason.did]} "
            f"[{numbers.setdefault(reason.item_id, len(numbers) + 1)}]"
            for reason in person.reasons
        )
        name = " ".join(_MARKUP.sub(" ", person.name).split())
        lines.append(f"- **{name}**: {did}")
    return "\n".join(lines), numbers


# --- What each person chose -------------------------------------------------------


async def preference(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[bool, str]:
    """Whether the person may be suggested in the workspace, and what to ask them about."""
    row = (
        await session.execute(
            select(WhoKnowsPreference.suggested, WhoKnowsPreference.ask_about).where(
                WhoKnowsPreference.workspace_id == workspace_id,
                WhoKnowsPreference.user_id == user_id,
            )
        )
    ).one_or_none()
    return (True, "") if row is None else (row.suggested, row.ask_about)


async def set_preference(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    suggested: bool,
    ask_about: str,
) -> None:
    """Kept without an event: that someone left is for them alone, not for the audit log."""
    chosen = {"suggested": suggested, "ask_about": ask_about}
    await session.execute(
        insert(WhoKnowsPreference)
        .values(workspace_id=workspace_id, user_id=user_id, **chosen)
        .on_conflict_do_update(
            index_elements=[WhoKnowsPreference.workspace_id, WhoKnowsPreference.user_id],
            set_={**chosen, "updated_at": datetime.now(UTC)},
        )
    )
