"""How well and how fast a question finds the right text, in English and in Italian.

    export SYNA_DATABASE_URL=postgresql+psycopg://syna:syna@localhost:5440/syna_test_bench
    uv run python scripts/bench_databases.py seed --rows 10000
    uv run python scripts/bench_search.py seed --fill 40000
    uv run python scripts/bench_search.py run

The texts are the sections of ``website/docs`` in English and those of the Italian sample
company. The questions below were written in other words than the sections they look for,
before any ranking was tried on them; four hundred more in each language are three of the words
of a sentence. Half of all of them are held out: a change is tuned on ``tune`` and judged on
``held out``. A plain BM25 over the same words is the comparison, and
``--fill`` adds notes made of shuffled sentences, in a project of their own, for the speed.

``run --judge FILE`` asks the questions of ``bench_search_questions.yaml`` instead, which are for
the choice between two rankings and never for tuning, and saves where the right text was found;
``compare OLD NEW`` sets two such files side by side, question by question.
No model is called. It only works on a database whose name starts with ``syna_test``.
"""

import argparse
import asyncio
import json
import math
import random
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from bench_databases import (
    BACKEND_DIR,
    Recorder,
    explain,
    people_of,
    require_bench_database,
    require_connected,
)
from sqlalchemy import event, insert, select

DOCS = BACKEND_DIR.parent / "website" / "docs"
SAMPLE = BACKEND_DIR / "src" / "syna" / "sample" / "data" / "it"
LATER = BACKEND_DIR / "scripts" / "bench_search_questions.yaml"
FIRST = 8

# What is asked, and the end of the names of the texts that answer it.
ENGLISH = [
    ("how do I stop colleagues from changing a finished document by mistake", ["Lock a page"]),
    ("who has read this document and when", ["See who opened a page"]),
    ("combine two records that describe the same customer", ["Merge duplicate rows"]),
    ("move unfinished tasks to the following iteration", ["Close a sprint"]),
    ("create an entry automatically every Monday", ["Rows that come back", "Recurring rows"]),
    (
        "take access away from an employee who is on leave",
        ["Suspend, reactivate or remove someone"],
    ),
    ("schedule a message for tomorrow morning", ["Send later"]),
    ("take back a message I sent a few seconds ago", ["Undo a message just sent"]),
    ("silence alerts for an hour", ["Pause notifications", "away and pausing notifications"]),
    ("which key encrypts stored credentials", ["The secret key", "generate the secrets"]),
    ("test that a backup can really be recovered", ["Practise a restore"]),
    ("colleague lost their phone and cannot log in", ["A member is locked out", "reset-two-step"]),
    ("revert everything a Notion archive brought in", ["3. Undo an import"]),
    ("does it work if I have no AI key", ["Without any model"]),
    ("see the browsers where my account is open", ["Where you're signed in"]),
    ("what is missing from the archive I download", ["What is left out"]),
    ("forward a mail to save it for later", ["Capture by e-mail"]),
    ("why is my shared link suspended", ["Statuses", "What visitors see when something is wrong"]),
    ("the assistant says it does not know", ["When the knowledge does not cover the question"]),
    ("propose a rewrite of a paragraph without touching it", ["Suggest an edit"]),
    ("nothing happens in the background, jobs are stuck", ["The worker"]),
    ("give each salesperson only their own records", ["Show each person only their rows"]),
    ("draw bars from the values of a table", ["Charts"]),
    ("collect answers from people outside with a questionnaire", ["Forms"]),
    ("return to how a document was last week", ["Get back an earlier version"]),
    ("recover something from the bin", ["Delete and restore"]),
    ("put the server behind nginx", ["Behind your own proxy", "Behind another reverse proxy"]),
    ("store uploads in a bucket", ["Files on another disk or on S3"]),
    ("move to a newer release of the software", ["Upgrade"]),
    ("log in with a fingerprint instead of a password", ["Passkeys"]),
    ("ask a group to vote on a date", ["Polls"]),
    ("record what I say instead of typing", ["Voice messages"]),
    ("catch up on a long discussion after holidays", ["What did I miss?"]),
    ("only managers may write in the company news channel", ["Announcement channels"]),
    ("which document mentions this one", ["Backlinks"]),
    ("make a paper copy of a document", ["Print or save as PDF"]),
    ("write a computed column from two others", ["Formulas"]),
    ("tasks that depend on each other over weeks", ["Timeline and dependencies"]),
    ("show addresses as pins", ["Places and maps"]),
    ("sum of a column at the bottom of the table", ["Calculations"]),
    ("load a spreadsheet into a table", ["Import and export CSV"]),
    ("invite a supplier who must see one channel", ["Invite a guest", "What a guest can do"]),
    ("log in with the company identity provider", ["Add the provider in Syna", "Who gets in"]),
    ("rebuild the index after changing something", ["Rebuilding the search index", "reindex"]),
    ("use a language model hosted in our own office", ["A model server on your network"]),
    ("flag a statement that is wrong", ["Report something wrong"]),
    ("the most confidential text a provider may receive", ["external processing ceiling"]),
    ("what each role is allowed to do", ["Roles", "Roles and confidentiality levels"]),
    ("read a text out of a scanned file I upload", ["Text extraction"]),
    ("pin a chat in my own group on the left", ["Your own sections for conversations"]),
]
ITALIAN = [
    ("quando l'app crea due volte lo stesso lavoro", ["interventi doppi", "Causa degli", "torna"]),
    ("quanto costa ogni utente al mese", ["Prezzi e piani"]),
    ("chi chiamo di notte se il servizio è fermo", ["Orari e copertura", "Procedura di escal"]),
    ("cosa deve fare un nuovo collega nei primi giorni", ["La prima settimana", "per chi arriva"]),
    ("possiamo restituire soldi a un cliente", ["Note di credito e rimborsi"]),
    ("quali persone vogliamo inserire in azienda quest'anno", ["Piano assunzioni"]),
    ("quanto guadagna uno sviluppatore", ["Fasce retributive"]),
    ("criterio con cui decidiamo le paghe", ["Principi retributivi"]),
    ("un estraneo ha aperto un file senza autenticarsi", ["link di esportazione", "l'accesso"]),
    ("la coda non si svuota e i telefoni aspettano", ["la sincronizzazione resta indietro"]),
    ("fare ripartire i processi uno per volta", ["Come riavviare i worker", "resta indietro"]),
    ("il cronometro non si ferma se il lavoro è in pausa", ["interventi sospesi", "Problemi not"]),
    ("allegare immagini quando non c'è rete", ["Foto senza campo", "Problemi noti"]),
    ("perché i tecnici non si fidano dei tragitti proposti", ["i percorsi suggeriti nel pilot"]),
    ("la schermata dei pianificatori ci mette troppo ad aprirsi", ["La bacheca di pianificaz"]),
    ("condizioni per prolungare l'accordo di due anni", ["Rinnovo e passaggio", "Scheda contr"]),
    ("entrare con le credenziali aziendali", ["Brentella e l'accesso unico"]),
    ("chi già paga meno del nuovo listino", ["clienti esistenti"]),
    ("come si decide se un ticket è grave", ["Priorità dei ticket"]),
    ("dove scrivere le scelte prese", ["Schede delle decisioni", "mettiamo le cose per iscr"]),
    ("passi per pubblicare una nuova versione negli store", ["Processo di rilascio"]),
    ("cosa è andato male durante la prova con il cliente", ["Retrospettiva: il pilota"]),
    ("chi può guardare i dati dei clienti in produzione", ["Policy di trattamento"]),
    ("cosa manca prima di uscire sul mercato", ["Checklist del lancio", "Checklist di rilascio"]),
    ("che giorno decidiamo se partire", ["data del go/no-go", "la settimana del go/no-go"]),
    ("risposte preparate da mandare a chi scrive", ["risposte-pronte-assistenza.md"]),
    ("i tecnici sono contenti dell'applicazione?", ["questionario-pilota-lagunare.csv"]),
    ("numero di richieste ricevute dall'help desk", ["Andamento dell'assistenza"]),
    ("come viaggia una modifica dal telefono al server", ["Architettura: sincronizzazione"]),
    ("cosa raccontiamo ai venditori sulla nuova versione", ["Domande frequenti sul lancio"]),
    ("lavorare in cantina senza segnale", ["modalità offline", "La modalità offline è attiva"]),
    ("aumenti di stipendio approvati dal consiglio", ["Dati per la revisione degli stipendi"]),
    ("perché abbiamo tenuto spenta la funzione dei tragitti", ["I percorsi suggeriti restano"]),
    ("proposte di giro che ignorano le abilità", ["ignorano le competenze dei tecnici"]),
    ("come sapere se le note sono arrivate", ["Mostrare lo stato della sincronizz", "offline"]),
    ("obiettivi della prova negli ospedali", ["Piano del pilota con Lagunare"]),
    ("lamentele dei nuovi arrivati", ["Cosa ci hanno detto gli ultimi due arrivati"]),
    ("il cliente valuta la concorrenza", ["Messaggio diretto: Marco e Luca"]),
    ("chi è di turno e cosa tenere d'occhio", ["Passaggi di consegne"]),
    ("ordine con cui aggiornare uffici e reparti", ["ordine del passaggio alla 3.0"]),
]


def english_texts() -> list[tuple[str, str]]:
    texts = []
    for path in sorted(DOCS.rglob("*.md")):
        source = path.read_text()
        name = re.search(r"^title: (.+)$", source, re.MULTILINE).group(1)
        parts = re.split(r"^#{2,4} (.+)$", source, flags=re.MULTILINE)
        for heading, body in zip(parts[1::2], parts[2::2], strict=True):
            if body.strip():
                texts.append((f"{name}: {heading}", body.strip()))
    return texts


def italian_texts() -> list[tuple[str, str]]:
    texts = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            body = next(
                (value[k] for k in ("body", "content") if isinstance(value.get(k), str)), ""
            )
            title = value.get("title") or value.get("name")
            if title and body.strip():
                texts.append((title, re.sub(r"\{\{\w+:([^}]+)\}\}", r"\1", body)))
            for part in value.values():
                walk(part)
        elif isinstance(value, list):
            for part in value:
                walk(part)

    for name in ("memory", "pages", "sources"):
        walk(yaml.safe_load((SAMPLE / f"{name}.yaml").read_text()))
    return texts


async def seed(fill: int) -> None:
    from syna.db import SessionLocal, engine
    from syna.memory.models import MemoryItem, MemoryKind
    from syna.search.indexing import index_item
    from syna.search.models import MemoryChunk
    from syna.search.text import chunk_hash, document_vector
    from syna.workspaces.models import Project, ProjectVisibility

    texts = english_texts() + italian_texts()
    async with SessionLocal() as session:
        await require_connected(session)
        owner = (await people_of(session))[0]
        if await session.scalar(select(Project.id).where(Project.name == "Search texts")):
            sys.exit("The texts are here already")
        workspace_id = await session.scalar(select(Project.workspace_id).limit(1))
        projects = {
            name: Project(
                workspace_id=workspace_id,
                name=name,
                slug=name.lower().replace(" ", "-"),
                visibility=ProjectVisibility.WORKSPACE,
                default_level_rank=10,
            )
            for name in ("Search texts", "Search fill")
        }
        session.add_all(projects.values())
        await session.flush()

        def item(project: str, title: str, body: str) -> dict[str, Any]:
            return {
                "workspace_id": workspace_id,
                "project_id": projects[project].id,
                "kind": MemoryKind.SOURCE,
                "title": title[:300],
                "body": body,
                "content_hash": chunk_hash(title, body),
                "source_type": "manual",
                "item_type": "note",
                "level_rank": 10,
                "created_by_id": owner,
            }

        ids = await session.scalars(
            insert(MemoryItem).returning(MemoryItem.id),
            [item("Search texts", title, body) for title, body in texts],
        )
        for item_id in ids.all():
            await index_item(session, item_id)
        shuffle = random.Random(7)
        sentences = [
            sentence
            for _, body in texts
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", body)
            if len(sentence) > 30
        ]
        words = sorted({word for sentence in sentences for word in re.findall(r"\w{4,}", sentence)})
        for start in range(0, fill, 1000):
            notes = [
                item(
                    "Search fill",
                    " ".join(shuffle.choices(words, k=5)),
                    " ".join(shuffle.choices(sentences, k=7))[:1200],
                )
                for _ in range(min(1000, fill - start))
            ]
            made = await session.scalars(insert(MemoryItem).returning(MemoryItem.id), notes)
            rows = select(
                MemoryItem.id,
                0,
                MemoryItem.body,
                MemoryItem.content_hash,
                document_vector(MemoryItem.title, MemoryItem.body),
            ).where(MemoryItem.id.in_(made.all()))
            names = ["item_id", "ordinal", "body", "content_hash", "search_vector"]
            await session.execute(insert(MemoryChunk).from_select(names, rows))
        await session.commit()
    async with engine.connect() as connection:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        for table in ("memory_items", "memory_chunks"):
            await connection.exec_driver_sql(f"VACUUM ANALYZE {table}")
    print(f"{len(texts)} texts and {fill} notes")


def remembered(texts: list[tuple[str, str]], count: int, seed: int) -> list[tuple[str, str]]:
    """Three of the words of a sentence, in no order, and the text they come from."""
    from syna.search.text import STOP_WORDS, fold

    choose = random.Random(seed)
    questions = []
    while len(questions) < count:
        title, body = choose.choice(texts)
        sentences = [re.findall(r"[^\W\d_]{3,}", part) for part in re.split(r"[.!?\n]", body)]
        sentences = [[w for w in words if fold(w) not in STOP_WORDS] for words in sentences]
        long = [words for words in sentences if len(words) >= 8]
        if long:
            words = choose.choice(long)
            questions.append((" ".join(choose.sample(words, 3)), title))
    return questions


def bm25(texts: list[tuple[str, str]]) -> Any:
    """The usual ranking, by the words as they are written: no stemming, no stop words."""
    from syna.search.text import STOP_WORDS, fold

    def words(text: str) -> list[str]:
        return [word for word in re.findall(r"\w+", fold(text)) if word not in STOP_WORDS]

    documents = [Counter(words(f"{title} {body}")) for title, body in texts]
    lengths = [sum(document.values()) for document in documents]
    mean = statistics.mean(lengths)
    holding = Counter(word for document in documents for word in document)

    def ranked(question: str) -> list[str]:
        scores = []
        for (title, _), document, length in zip(texts, documents, lengths, strict=True):
            score = 0.0
            for word in set(words(question)):
                count = document[word]
                rarity = math.log(1 + (len(texts) - holding[word] + 0.5) / (holding[word] + 0.5))
                score += rarity * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * length / mean))
            scores.append((score, title))
        return [title for score, title in sorted(scores, reverse=True)[:FIRST] if score > 0]

    return ranked


def position(found: list[str], wanted: list[str]) -> int | None:
    for index, title in enumerate(found):
        if any(part in title for part in wanted):
            return index
    return None


def sign_test(better: int, worse: int) -> float:
    """How likely it is to differ at least this much when neither ranking is better."""
    asked, least = better + worse, min(better, worse)
    return min(1.0, sum(math.comb(asked, k) for k in range(least + 1)) * 2 / 2**asked)


def compare(old: str, new: str) -> None:
    before, after = (json.loads(Path(name).read_text()) for name in (old, new))
    heads = f"{'questions':>10}{'first':>12}{'in 5':>12}{'mrr':>14}{'better/worse':>14}{'p':>7}"
    print(f"{'':26}{heads}")
    for name in before:
        pairs = [(before[name][question], after[name][question]) for question in before[name]]
        places = [[FIRST if place is None else place for place in pair] for pair in pairs]
        better = sum(b < a for a, b in places)
        worse = sum(b > a for a, b in places)
        cells = []
        for limit in (1, 5):
            shares = [sum(pair[side] < limit for pair in places) / len(places) for side in (0, 1)]
            cells.append(f"{shares[0]:>5.0%} {shares[1]:>5.0%}")
        ranks = [
            sum(1 / (pair[side] + 1) for pair in places if pair[side] < FIRST) / len(places)
            for side in (0, 1)
        ]
        print(
            f"{name:26}{len(places):>10} {cells[0]} {cells[1]}   {ranks[0]:.3f} {ranks[1]:.3f}"
            f"{f'{better}/{worse}':>14}{sign_test(better, worse):>7.3f}"
        )


async def run(args: argparse.Namespace) -> dict[str, dict[str, int | None]] | None:
    from syna.db import SessionLocal, engine
    from syna.permissions import Principal
    from syna.search.service import search
    from syna.workspaces.models import Project

    texts = {"English": english_texts(), "Italian": italian_texts()}
    for language, questions in (("English", ENGLISH), ("Italian", ITALIAN)):
        for _, wanted in questions:
            if not any(part in title for title, _ in texts[language] for part in wanted):
                sys.exit(f"No text is named {wanted}")
    async with SessionLocal() as session:
        await require_connected(session)
        principal = Principal(user_id=(await people_of(session))[0])
        project = await session.scalar(select(Project.id).where(Project.name == "Search texts"))
        workspace = await session.scalar(select(Project.workspace_id).limit(1))
    if project is None:
        sys.exit("No texts here: seed them first")
    plain = bm25(texts["English"] + texts["Italian"])

    async def ours(question: str, projects: list | None) -> list[str]:
        async with SessionLocal() as session:
            answer = await search(
                session,
                principal,
                question,
                workspace_ids=[workspace],
                project_ids=projects,
                match="any",
                lexical_only=True,
                limit=FIRST,
            )
        return [hit.title for hit in answer.hits]

    if args.judge:
        asked_later = yaml.safe_load(LATER.read_text())
        sets = {
            f"{name}, written later": [(entry["ask"], entry["in"]) for entry in entries]
            for name, entries in asked_later.items()
        }
        sets |= {
            f"{name}, held out": questions[1::2]
            for name, questions in (("English", ENGLISH), ("Italian", ITALIAN))
        }
        return {
            name: {
                question: position(await ours(question, [project]), wanted)
                for question, wanted in questions
            }
            for name, questions in sets.items()
        }

    print(f"{'':46}{'questions':>10}{'first':>8}{'in 8':>8}{'mrr':>8}")
    asked = {
        ("English", "in other words"): ENGLISH,
        ("Italian", "in other words"): ITALIAN,
        ("English", "half remembered"): None,
        ("Italian", "half remembered"): None,
    }
    for (language, kind), questions in asked.items():
        for half, part in enumerate(("tune", "held out")):
            if args.tune and part != "tune":
                continue
            chosen = (
                questions[half::2]
                if questions
                else [(q, [title]) for q, title in remembered(texts[language], 200, half)]
            )
            for name in ("syna", "bm25"):
                places = []
                for question, wanted in chosen:
                    found = await ours(question, [project]) if name == "syna" else plain(question)
                    places.append(position(found, wanted))
                    if args.missed and name == "syna" and questions and places[-1] is None:
                        print(f"   missed: {question}\n           {found[:4]}")
                met = [place for place in places if place is not None]
                print(
                    f"{f'{language} {kind}, {part}, {name}':46}{len(chosen):>10}"
                    f"{sum(place == 0 for place in met) / len(chosen):>8.0%}"
                    f"{len(met) / len(chosen):>8.0%}"
                    f"{sum(1 / (place + 1) for place in met) / len(chosen):>8.2f}",
                    flush=True,
                )
    if args.speed:
        recorder = Recorder()
        walls, executions = [], []
        event.listen(engine.sync_engine, "before_cursor_execute", recorder)
        for question, _ in ENGLISH[:: args.speed] + ITALIAN[:: args.speed]:
            recorder.sent.clear()
            started = time.perf_counter()
            await ours(question, None)
            walls.append((time.perf_counter() - started) * 1000)
            sent = list(recorder.sent)
            executions.append((await explain(sent, args.show))[1])
            args.show = False
        event.remove(engine.sync_engine, "before_cursor_execute", recorder)
        print(
            f"\neverything in the workspace: median {statistics.median(walls):.0f} ms, "
            f"worst {max(walls):.0f} ms, in PostgreSQL {statistics.median(executions):.0f} ms"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    options = commands.add_parser("seed")
    options.add_argument("--fill", type=int, default=40_000)
    options = commands.add_parser("run")
    options.add_argument("--speed", type=int, default=5, help="time every n-th question; 0: none")
    options.add_argument("--tune", action="store_true", help="leave the held out questions alone")
    options.add_argument("--missed", action="store_true", help="print the questions of tune missed")
    options.add_argument("--show", action="store_true", help="print the slow plans of the first")
    options.add_argument("--judge", metavar="FILE", help="save the places of the later questions")
    options = commands.add_parser("compare")
    options.add_argument("old")
    options.add_argument("new")
    args = parser.parse_args()
    if args.command == "compare":
        return compare(args.old, args.new)
    require_bench_database()
    found = asyncio.run(seed(args.fill) if args.command == "seed" else run(args))
    if found:
        Path(args.judge).write_text(json.dumps(found, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
