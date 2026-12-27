"""The outcome of a review as a file, for who asks how the accesses are checked."""

import csv
import io
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.csvio import inert
from syna.mail import language_of
from syna.reviews import lists
from syna.reviews.models import AccessReview, AccessReviewEntry, AccessReviewList, ListKind

_WORDS = {
    "en": {
        "columns": (
            "Review started",
            "Review finished",
            "Kind",
            "Name",
            "Person",
            "E-mail",
            "External",
            "Has",
            "Until",
            "Answer",
            "Answered by",
            "Answered on",
        ),
        "yes": "yes",
        "no": "no",
        "group": "Group",
        "project": "Private project",
        "admins": "Administration of the workspace",
        "in_group": "In the group",
        "responsible": "Responsible for the group",
        "owner": "Owner",
        "admin": "Admin",
        "editor": "Editor",
        "viewer": "Viewer",
        "people": "Duty: people",
        "ai": "Duty: AI and costs",
        "security": "Duty: security and activity",
        "keep": "Kept",
        "remove": "Removed",
        "gone": "Already without it",
        "trashed": "Not checked, the project was in the trash",
        "by_group": "still opens it through a group",
        "none": "No answer, kept",
        "open": "No answer yet",
    },
    "it": {
        "columns": (
            "Inizio della revisione",
            "Fine della revisione",
            "Tipo",
            "Nome",
            "Persona",
            "E-mail",
            "Esterna",
            "Ha",
            "Fino al",
            "Risposta",
            "Risposta di",
            "Risposta il",
        ),
        "yes": "sì",
        "no": "no",
        "group": "Gruppo",
        "project": "Progetto privato",
        "admins": "Amministrazione dello spazio di lavoro",
        "in_group": "Nel gruppo",
        "responsible": "Responsabile del gruppo",
        "owner": "Proprietario",
        "admin": "Amministratore",
        "editor": "Editor",
        "viewer": "Lettore",
        "people": "Compito: persone",
        "ai": "Compito: AI e costi",
        "security": "Compito: sicurezza e registro",
        "keep": "Mantenuto",
        "remove": "Tolto",
        "gone": "Non l'aveva già più",
        "trashed": "Non controllato, il progetto era nel cestino",
        "by_group": "lo apre ancora tramite un gruppo",
        "none": "Nessuna risposta, mantenuto",
        "open": "Ancora nessuna risposta",
    },
}


async def as_csv(
    session: AsyncSession, review: AccessReview, zone: ZoneInfo, language: str | None
) -> str:
    words = _WORDS[language_of(language)]

    def day(moment) -> str:
        return moment.astimezone(zone).date().isoformat() if moment else ""

    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(words["columns"])
    first = case({ListKind.ADMINS: 0, ListKind.GROUP: 1}, value=AccessReviewList.kind, else_=2)
    # Of a review that ended, as it was then.
    by_group = AccessReviewEntry.by_group if review.finished_at else lists.by_group()
    for listed, entry, through in await session.execute(
        select(AccessReviewList, AccessReviewEntry, by_group)
        .join(AccessReviewEntry, AccessReviewEntry.list_id == AccessReviewList.id)
        .where(AccessReviewList.review_id == review.id)
        .order_by(first, func.lower(AccessReviewList.name), AccessReviewList.id)
        .order_by(func.lower(AccessReviewEntry.name), AccessReviewEntry.id)
    ):
        silent = "none" if review.finished_at else "open"
        became = words[entry.answer or silent]
        if through and entry.answer is not None:
            became = f"{became}, {words['by_group']}"
        cells = (
            day(review.created_at),
            day(review.finished_at),
            words[listed.kind],
            listed.name,
            entry.name,
            entry.email,
            words["yes" if entry.is_external else "no"],
            ", ".join(words.get(held, held) for held in entry.holds) or words["in_group"],
            entry.ends_on.isoformat() if entry.ends_on else "",
            became,
            entry.answered_by or "",
            day(entry.answered_at),
        )
        writer.writerow([inert(cell) for cell in cells])
    return output.getvalue()


async def find(
    session: AsyncSession, workspace_id: uuid.UUID, review_id: uuid.UUID
) -> AccessReview | None:
    return await session.scalar(
        select(AccessReview).where(
            AccessReview.id == review_id, AccessReview.workspace_id == workspace_id
        )
    )
