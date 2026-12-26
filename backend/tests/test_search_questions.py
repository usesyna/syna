"""Retrieval for questions: any meaningful word, ranked by coverage, measured on a small set.

The notes and questions below are in English and Italian, written the way people
ask: the question rarely repeats every word of the note that answers it. Each
question names the note that should be among the first three passages.
"""

import uuid
from dataclasses import dataclass, field

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.search import service as search_service
from syna.search.service import Match
from syna.search.text import Term, question_terms

from .conftest import World
from .search_support import install_embeddings, note, run_jobs

NOTES = {
    "passport": (
        "Passaporto Marco",
        "Il passaporto di Marco Rossi scade il 14 marzo 2027. Per il rinnovo serve prenotare "
        "in questura con due mesi di anticipo.",
    ),
    "deploy": (
        "Server deployment checklist",
        "Before each production deployment, run the database migrations, check the error "
        "budget and announce the release in the ops channel.",
    ),
    "holidays": (
        "Ferie estive 2026",
        "L'ufficio resta chiuso dal 10 al 21 agosto. Le richieste di ferie vanno inviate entro "
        "il 30 giugno al responsabile.",
    ),
    "wifi": (
        "Guest network",
        "The guest Wi-Fi password is rotated every Monday. Visitors ask reception for the "
        "current password; the network name is ACME-Guest.",
    ),
    "expenses": (
        "Rimborso spese trasferte",
        "Le spese di viaggio vengono rimborsate entro 30 giorni dalla presentazione della nota "
        "spese con le ricevute originali.",
    ),
    "onboarding": (
        "Customer onboarding",
        "New enterprise customers get a kickoff call within five business days, a dedicated "
        "success manager and a shared channel.",
    ),
    "contract": (
        "Contratto fornitore Alfa",
        "Il contratto con Alfa Logistica è stato rinnovato fino al 31 dicembre 2027, con penale "
        "del 5% sui ritardi di consegna.",
    ),
    "parking": (
        "Parking rules",
        "Employees may park on levels -1 and -2 of the garage. Visitors use the spaces near the "
        "entrance, booked through reception.",
    ),
    "budget": (
        "Budget marketing Q3",
        "Il budget marketing del terzo trimestre è di 45.000 euro, di cui metà destinata alle "
        "fiere di settembre.",
    ),
    "outage": (
        "Incident review",
        "The outage on May 12 was caused by an expired TLS certificate on the load balancer. "
        "Certificates now renew automatically.",
    ),
    "laptop": (
        "Laptop policy",
        "Every new hire receives a laptop on the first day. Lost or stolen laptops must be "
        "reported to IT within 24 hours.",
    ),
    "canteen": (
        "Orari mensa",
        "La mensa aziendale è aperta dalle 12:00 alle 14:30, dal lunedì al venerdì. Il menù "
        "vegetariano è sempre disponibile.",
    ),
    "review": (
        "Code review guidelines",
        "Every pull request needs one approving review. Reviews should be completed within one "
        "business day; large changes need two reviewers.",
    ),
    "insurance": (
        "Assicurazione sanitaria",
        "I dipendenti hanno una polizza sanitaria integrativa che copre visite specialistiche e "
        "cure dentistiche fino a 2.000 euro l'anno.",
    ),
    "move": (
        "Office move",
        "The Milan office moves to Via Tortona 27 on 1 September. Desks are assigned by team; "
        "boxes are delivered the week before.",
    ),
    "reset": (
        "Procedura reset password",
        "Per reimpostare la password aziendale apri il portale self-service e conferma con il "
        "codice ricevuto via SMS.",
    ),
    "release": (
        "Release train",
        "Mobile apps ship every second Thursday. The release branch is cut on Monday and QA "
        "signs off on Wednesday.",
    ),
    "safety": (
        "Formazione sicurezza",
        "Il corso obbligatorio sulla sicurezza sul lavoro dura otto ore e va ripetuto ogni "
        "cinque anni.",
    ),
    "invoice": (
        "Invoice INV-2041",
        "Invoice INV-2041 for the Beta project was paid on 3 June after a two-week delay.",
    ),
    "remote": (
        "Smart working",
        "Si può lavorare da casa fino a due giorni a settimana, concordandoli con il proprio "
        "responsabile.",
    ),
    "billing": (
        "Ciclo di fatturazione",
        "La fatturazione ai clienti avviene l'ultimo giorno lavorativo del mese, dopo la "
        "verifica delle ore registrate.",
    ),
    "warehouse": (
        "Costruzione nuovo magazzino",
        "I lavori di costruzione del magazzino di Bologna iniziano a febbraio e durano sei mesi.",
    ),
    "licences": (
        "Licenze software",
        "Il software di contabilità costa 1.200 euro all'anno per utente, rinnovo a gennaio.",
    ),
}

QUESTIONS = [
    ("Quando scade il passaporto?", "passport"),
    ("What do we need to check before deploying to production?", "deploy"),
    ("Entro quando devo chiedere le ferie?", "holidays"),
    ("How do visitors get the wifi password?", "wifi"),
    ("Come mi faccio rimborsare un viaggio di lavoro?", "expenses"),
    ("What happens after a new enterprise customer signs?", "onboarding"),
    ("Fino a quando vale il contratto con Alfa?", "contract"),
    ("Where can employees park their cars?", "parking"),
    ("Quanto abbiamo di budget per il marketing nel Q3?", "budget"),
    ("What caused the outage in May?", "outage"),
    ("What should I do if I lose my laptop?", "laptop"),
    ("A che ora apre la mensa?", "canteen"),
    ("How many approvals does a pull request need?", "review"),
    ("L'assicurazione copre il dentista?", "insurance"),
    ("When are we moving to the new Milan office?", "move"),
    ("Come resetto la password?", "reset"),
    ("How often do we release the mobile app?", "release"),
    ("Ogni quanto va ripetuto il corso di sicurezza?", "safety"),
    ("Was INV-2041 paid?", "invoice"),
    ("Quanti giorni posso lavorare da casa?", "remote"),
    ("Quando mandiamo le fatture?", "billing"),
    ("Quanto costa il software di contabilità?", "licences"),
]


async def _corpus(db: AsyncSession, world: World) -> dict[uuid.UUID, str]:
    names = {}
    for name, (title, body) in NOTES.items():
        item = await note(db, world.owner, world.general, title, body, level_rank=0)
        names[item.id] = name
    await run_jobs()
    return names


@dataclass
class Measure:
    # Questions whose note is the first passage, among the first three, and passages returned.
    first: set[str] = field(default_factory=set)
    top3: set[str] = field(default_factory=set)
    returned: int = 0

    def line(self, label: str) -> str:
        count = len(QUESTIONS)
        return (
            f"{label}: first {len(self.first)}/{count}, top 3 {len(self.top3)}/{count}, "
            f"{self.returned / count:.1f} passages a question"
        )


async def _measure(
    db: AsyncSession, world: World, names: dict[uuid.UUID, str], match: Match
) -> Measure:
    measure = Measure()
    for question, expected in QUESTIONS:
        passages = await search_service.retrieve(
            db, world.viewer.principal, question, k=8, match=match
        )
        found = [names[passage.item_id] for passage in passages]
        if found[:1] == [expected]:
            measure.first.add(question)
        if expected in found[:3]:
            measure.top3.add(question)
        measure.returned += len(found)
    return measure


async def _compare(db: AsyncSession, world: World, label: str) -> None:
    names = await _corpus(db, world)

    every_word = await _measure(db, world, names, "all")
    any_word = await _measure(db, world, names, "any")

    print(f"\n{every_word.line(f'{label}, every word')}\n{any_word.line(f'{label}, any word')}")
    assert every_word.top3 <= any_word.top3
    assert len(any_word.top3) >= len(QUESTIONS) - 2
    # Weak matches do not flood the passages.
    assert any_word.returned <= 3 * len(QUESTIONS)


async def test_questions_find_their_note_by_words(db: AsyncSession, world: World) -> None:
    await _compare(db, world, "words only")


async def test_questions_find_their_note_with_vectors(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_embeddings(monkeypatch)
    await _compare(db, world, "hybrid")


def test_question_terms_keep_what_matters() -> None:
    terms = question_terms('Quando scade il "piano di lancio" di INV-2041 e v2.1, -bozza?')

    assert terms.terms == [
        Term("piano di lancio", phrase=True),
        Term("scade", prefix="scade"),
        Term("inv-2041"),
        Term("v2.1"),
    ]
    assert terms.excluded == ["bozza"]
    assert question_terms("What is it, and when?").terms == []
    assert [t.text for t in question_terms("Qual è il budget dell'azienda?").terms] == [
        "budget",
        "azienda",
    ]


async def test_what_the_reader_cannot_read_never_weighs_on_the_ranking(
    db: AsyncSession, world: World
) -> None:
    for number in range(9):
        await note(
            db, world.owner, world.general, f"Filler {number}", "Nothing here.", level_rank=0
        )
    kestrel = await note(
        db, world.owner, world.general, "Kestrel notes", "A kestrel sighting.", level_rank=0
    )
    plan = await note(
        db, world.owner, world.general, "Spring plan", "The migration starts.", level_rank=0
    )
    await run_jobs()
    question = "When does the kestrel migration start?"

    async def found() -> set[uuid.UUID]:
        passages = await search_service.retrieve(db, world.viewer.principal, question, k=20)
        return {passage.item_id for passage in passages}

    assert await found() == {kestrel.id, plan.id}
    # Many items the viewer cannot read say "migration" and "start": counted, they would
    # make them common words and drop the passage that matches only them.
    for number in range(20):
        await note(
            db,
            world.owner,
            world.general,
            f"Migration {number}",
            "Kestrel migration starts.",
            level_rank=30,
        )
        await note(db, world.owner, world.secret, f"Hidden {number}", "Kestrel migration.")
        await note(db, world.outsider, world.other_general, f"Other {number}", "Migration.")
    await run_jobs()
    assert await found() == {kestrel.id, plan.id}
    # The same items, readable, do make it common.
    assert plan.id not in {
        passage.item_id
        for passage in await search_service.retrieve(db, world.owner.principal, question, k=20)
    }


async def test_a_note_about_the_word_comes_before_a_long_one_that_names_it(
    db: AsyncSession, world: World
) -> None:
    """Both have every word: how often it occurs, and in how much text, tells them apart."""
    aside = "The canteen, the garden and the bicycle room are open to all. " * 12
    passing = await note(
        db, world.owner, world.general, "House rules", f"{aside}A kestrel nests here. {aside}"
    )
    about = await note(
        db,
        world.owner,
        world.general,
        "Birds",
        "The kestrel hunts by hovering. A kestrel nests in April and a kestrel lays five eggs.",
    )
    for number in range(6):
        await note(db, world.owner, world.general, f"Filler {number}", "Nothing here.")
    await run_jobs()

    passages = await search_service.retrieve(
        db, world.owner.principal, "Where can I see the kestrel?", k=8
    )
    assert [passage.item_id for passage in passages] == [about.id, passing.id]
    # The search tells the planner what matching a text costs, for itself only.
    assert await db.scalar(text("SHOW cpu_operator_cost")) == "0.0025"


async def test_words_side_by_side_bring_a_note_among_the_ones_kept(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """How near the words are counts before the best are kept, not only among those."""
    monkeypatch.setattr(search_service, "TEXT_CANDIDATES", 1)
    apart = " Tables and chairs are stacked by the door every evening before we close."
    scattered = await note(
        db, world.owner, world.general, "Evening", f"The kestrel left.{apart} The lantern is on."
    )
    together = await note(
        db, world.owner, world.general, "Night", f"The kestrel lantern left.{apart} It is on now."
    )
    for number in range(6):
        await note(db, world.owner, world.general, f"Filler {number}", "Nothing here.")
    await run_jobs()

    passages = await search_service.retrieve(
        db, world.owner.principal, "Where is the kestrel lantern?", k=8
    )
    assert [passage.item_id for passage in passages] == [together.id]
    assert scattered.id != together.id


async def test_a_search_that_fails_says_why_and_leaves_the_settings_it_found(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await note(db, world.owner, world.general, *NOTES["wifi"])
    await run_jobs()

    await db.execute(text("SET LOCAL cpu_operator_cost = 0.5"))
    await search_service.retrieve(db, world.owner.principal, "Where is the password?")
    assert await db.scalar(text("SHOW cpu_operator_cost")) == "0.5"

    async def fails(session: AsyncSession, *_: object) -> list:
        return list(await session.execute(text("SELECT 1 / 0")))

    monkeypatch.setattr(search_service, "_best_covering", fails)
    with pytest.raises(DBAPIError, match="division by zero"):
        await search_service.retrieve(db, world.owner.principal, "Where is the password?")
    await db.rollback()


async def test_the_search_box_keeps_every_word(db: AsyncSession, world: World) -> None:
    await note(db, world.owner, world.general, *NOTES["passport"], level_rank=0)
    await run_jobs()

    asked = await world.viewer.client.get("/search", params={"q": "Quando scade il passaporto?"})
    typed = await world.viewer.client.get("/search", params={"q": "passaporto scade"})

    assert asked.json()["hits"] == []
    assert [hit["title"] for hit in typed.json()["hits"]] == ["Passaporto Marco"]


async def test_a_question_can_exclude_words_and_keep_a_phrase(
    db: AsyncSession, world: World
) -> None:
    guest = await note(db, world.owner, world.general, *NOTES["wifi"], level_rank=0)
    reset = await note(db, world.owner, world.general, *NOTES["reset"], level_rank=0)
    await run_jobs()

    async def found(question: str) -> list[uuid.UUID]:
        passages = await search_service.retrieve(db, world.viewer.principal, question)
        return [passage.item_id for passage in passages]

    assert set(await found("Where is the password?")) == {guest.id, reset.id}
    assert await found("Where is the password? -guest") == [reset.id]
    assert await found('Who knows the "current password"?') == [guest.id]
    assert await found('Who knows the "password current"?') == []
