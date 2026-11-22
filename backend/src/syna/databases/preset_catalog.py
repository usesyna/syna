"""Bilingual database schemas, views, illustrative rows and suggested rules."""

from dataclasses import dataclass, field
from typing import Any, Literal

from syna.databases.models import DatabaseViewLayout as Layout
from syna.databases.properties import PropertyType as T

Label = tuple[str, str]
Filter = tuple[str, str, Any]
DatabasePreset = Literal[
    "issue-tracker", "meeting-notes", "decisions-log", "crm", "content-calendar", "okrs"
]


@dataclass(frozen=True)
class Column:
    key: str
    name: Label
    type: T
    options: tuple[Label, ...] = ()
    config: dict[str, Any] = field(default_factory=dict)
    groups: tuple[str, ...] = ()


@dataclass(frozen=True)
class View:
    name: Label
    layout: Layout = Layout.TABLE
    group: str | None = None
    date: str | None = None
    filter: Filter | None = None
    sort: str | None = None
    sum: str | None = None


@dataclass(frozen=True)
class Example:
    title: Label
    values: dict[str, Any]


@dataclass(frozen=True)
class Suggestion:
    name: Label
    trigger: dict[str, Any]
    action: dict[str, Any]
    filters: tuple[Filter, ...] = ()


@dataclass(frozen=True)
class Preset:
    name: Label
    summary: Label
    description: Label
    title: Label
    columns: tuple[Column, ...]
    views: tuple[View, ...]
    examples: tuple[Example, ...]
    suggestions: tuple[Suggestion, ...]


TITLE = ("Title", "Titolo")
STATUS = ("Status", "Stato")
OWNER = ("Owner", "Responsabile")
WORKFLOW = ("to_do", "in_progress", "in_progress", "complete")


PRESETS: dict[DatabasePreset, Preset] = {
    "issue-tracker": Preset(
        ("Issue tracker", "Issue tracker"),
        ("Issues, priorities and assignees", "Segnalazioni, priorità, chi le segue"),
        (
            "Track team issues with status, priority and due dates. "
            "Each row is a page for discussing the issue.",
            "Le segnalazioni del team con stato, priorità e scadenza. "
            "Ogni riga è una pagina dove si discute il problema.",
        ),
        TITLE,
        (
            Column("key", ("Issue key", "Codice"), T.UNIQUE_ID, config={"prefix": "ISSUE"}),
            Column(
                "status",
                STATUS,
                T.STATUS,
                (
                    ("To do", "Da fare"),
                    ("In progress", "In corso"),
                    ("In review", "In revisione"),
                    ("Done", "Fatto"),
                ),
                groups=WORKFLOW,
            ),
            Column(
                "priority",
                ("Priority", "Priorità"),
                T.SELECT,
                (
                    ("High", "Alta"),
                    ("Medium", "Media"),
                    ("Low", "Bassa"),
                ),
            ),
            Column("assignee", ("Assignee", "Assegnata a"), T.PERSON),
            Column("reporter", ("Reporter", "Segnalata da"), T.PERSON),
            Column(
                "type",
                ("Type", "Tipo"),
                T.SELECT,
                (
                    ("Task", "Attività"),
                    ("Bug", "Bug"),
                    ("Story", "Storia"),
                ),
            ),
            Column(
                "labels",
                ("Labels", "Etichette"),
                T.MULTI_SELECT,
                (
                    ("Billing", "Fatturazione"),
                    ("Access", "Accesso"),
                    ("Export", "Esportazione"),
                ),
            ),
            Column("due", ("Due date", "Scadenza"), T.DATE),
            Column("completed", ("Completed on", "Completata il"), T.DATE),
            Column("parent", ("Parent issue", "Segnalazione padre"), T.RELATION),
            Column("related", ("Related issues", "Collegata a"), T.RELATION),
        ),
        (
            View(("All issues", "Tutte")),
            View(("By status", "Per stato"), Layout.BOARD, group="status"),
            View(("My issues", "Le mie"), Layout.LIST, filter=("assignee", "contains", "me")),
            View(("Backlog", "Da fare"), Layout.LIST, filter=("status", "equals", 0)),
            View(("Due dates", "Scadenze"), Layout.TIMELINE, date="due"),
        ),
        (
            Example(
                ("Invoice PDF omits the discount", "Il PDF della fattura non mostra lo sconto"),
                {"status": 1, "priority": 0, "type": 1, "labels": [0], "due": 3},
            ),
            Example(
                ("SSO is slow in the morning", "Accesso con SSO lento al mattino"),
                {"status": 0, "priority": 1, "type": 1, "labels": [1], "due": 6},
            ),
            Example(
                ("CSV export has no headers", "Esportazione CSV senza intestazioni"),
                {"status": 2, "priority": 2, "type": 1, "labels": [2], "due": 9},
            ),
        ),
        (
            Suggestion(
                (
                    "When an issue is done, notify the reporter.",
                    "Quando lo stato diventa Fatto, avvisa chi l'ha segnalata.",
                ),
                {"type": "property_changed", "property": "status", "to": 3},
                {"type": "notify", "recipient_property": "reporter"},
            ),
            Suggestion(
                (
                    "Send a weekly roundup of open high-priority issues.",
                    "Ogni settimana, manda un riepilogo delle segnalazioni Alta ancora aperte.",
                ),
                {"type": "schedule", "every": "weekly", "weekday": "monday"},
                {"type": "digest"},
                (("status", "is_any_of", [0, 1, 2]), ("priority", "equals", 0)),
            ),
        ),
    ),
    "meeting-notes": Preset(
        ("Meetings", "Riunioni"),
        ("Notes, decisions and actions", "Verbali con decisioni e azioni"),
        (
            "One page per meeting, with a reusable meeting notes template.",
            "Un verbale per riunione, fatto con il modello «Verbale di riunione».",
        ),
        TITLE,
        (
            Column("date", ("Date", "Data"), T.DATE),
            Column(
                "type",
                ("Type", "Tipo"),
                T.SELECT,
                (
                    ("Weekly", "Settimanale"),
                    ("Customer", "Cliente"),
                    ("Retrospective", "Retrospettiva"),
                ),
            ),
            Column("participants", ("Attendees", "Partecipanti"), T.PERSON),
            Column("decisions", ("Decisions", "Decisioni"), T.TEXT),
            Column("actions", ("Open actions", "Azioni aperte"), T.NUMBER),
        ),
        (
            View(("Recent", "Recenti"), sort="date"),
            View(("Calendar", "Calendario"), Layout.CALENDAR, date="date"),
            View(("By type", "Per tipo"), Layout.BOARD, group="type"),
        ),
        (
            Example(
                ("Weekly launch meeting", "Settimanale del lancio"),
                {"date": -2, "type": 0, "actions": 3},
            ),
            Example(
                ("Customer call", "Call con il cliente"), {"date": -5, "type": 1, "actions": 1}
            ),
            Example(
                ("Sprint retrospective", "Retrospettiva dello sprint"),
                {"date": -8, "type": 2, "actions": 0},
            ),
        ),
        (
            Suggestion(
                (
                    "After a meeting, create a task for each assigned action.",
                    "Dopo ogni riunione, crea un'attività per ogni azione assegnata.",
                ),
                {"type": "date_reached", "property": "date", "offset_days": 1},
                {"type": "create_tasks_from_actions"},
            ),
        ),
    ),
    "decisions-log": Preset(
        ("Decisions", "Decisioni"),
        ("What was decided, why and until when", "Registro: cosa, perché, fino a quando"),
        (
            "Record the context, decision maker and review date for each decision.",
            "Ogni decisione con chi l'ha presa, il contesto e quando riesaminarla.",
        ),
        ("Decision", "Decisione"),
        (
            Column(
                "status",
                STATUS,
                T.STATUS,
                (
                    ("Proposed", "Proposta"),
                    ("Decided", "Presa"),
                    ("Superseded", "Superata"),
                ),
                groups=("to_do", "complete", "complete"),
            ),
            Column("date", ("Date", "Data"), T.DATE),
            Column("owner", ("Decision maker", "Chi decide"), T.PERSON),
            Column("context", ("Context", "Contesto"), T.URL),
            Column("review", ("Review date", "Riesaminare il"), T.DATE),
        ),
        (
            View(("Log", "Registro"), sort="date"),
            View(
                ("To review", "Da riesaminare"),
                Layout.LIST,
                filter=("review", "on_or_before", "today"),
            ),
        ),
        (
            Example(
                ("Public launch in January", "Lancio pubblico a gennaio"),
                {"status": 1, "date": -2, "review": 30},
            ),
            Example(
                ("One price list for distributors", "Listino unico per i distributori"),
                {"status": 0, "date": -1},
            ),
            Example(
                ("No mobile app in Q1", "Niente app mobile nel Q1"),
                {"status": 1, "date": -5, "review": 50},
            ),
        ),
        (
            Suggestion(
                (
                    "On the review date, notify the decision maker.",
                    "Il giorno del riesame, avvisa chi ha deciso.",
                ),
                {"type": "date_reached", "property": "review", "offset_days": 0},
                {"type": "notify", "recipient_property": "owner"},
            ),
        ),
    ),
    "crm": Preset(
        ("CRM", "CRM"),
        ("Companies, stages and deal value", "Aziende, fasi, valore"),
        (
            "Track deals in a pipeline that totals their value by stage.",
            "Le trattative in corso, per fase. Il valore si somma per colonna.",
        ),
        ("Company", "Azienda"),
        (
            Column(
                "stage",
                ("Stage", "Fase"),
                T.STATUS,
                (
                    ("Contact", "Contatto"),
                    ("Qualified", "Qualificato"),
                    ("Offer", "Offerta"),
                    ("Negotiation", "Trattativa"),
                    ("Won", "Vinto"),
                ),
                groups=("to_do", "in_progress", "in_progress", "in_progress", "complete"),
            ),
            Column("value", ("Value", "Valore"), T.NUMBER, config={"format": "euro"}),
            Column("contact", ("Contact", "Referente"), T.TEXT),
            Column("owner", OWNER, T.PERSON),
            Column("followup", ("Next step", "Prossimo passo"), T.DATE),
            Column(
                "source",
                ("Source", "Fonte"),
                T.SELECT,
                (
                    ("Referral", "Passaparola"),
                    ("Inbound", "In entrata"),
                    ("Outbound", "In uscita"),
                ),
            ),
        ),
        (
            View(("Pipeline", "Pipeline"), Layout.BOARD, group="stage", sum="value"),
            View(("All companies", "Tutte le aziende")),
            View(
                ("To follow up", "Da richiamare"),
                Layout.LIST,
                filter=("followup", "on_or_before", "today"),
            ),
        ),
        (
            Example(
                ("Northwind Group", "Gruppo Esposito"), {"stage": 0, "value": 42000, "followup": 5}
            ),
            Example(
                ("Colombo Hardware", "Ferramenta Colombo"),
                {"stage": 1, "value": 6500, "followup": 2},
            ),
            Example(("Bianchi Ltd", "Bianchi Srl"), {"stage": 2, "value": 18000, "followup": -1}),
            Example(
                ("Moretti Studio", "Studio Moretti"), {"stage": 3, "value": 12000, "followup": 6}
            ),
        ),
        (
            Suggestion(
                (
                    "When a deal is won, create an onboarding project.",
                    "Quando una trattativa passa a Vinto, crea il progetto di onboarding.",
                ),
                {"type": "property_changed", "property": "stage", "to": 4},
                {"type": "create_onboarding_project"},
            ),
            Suggestion(
                (
                    "Notify the owner when a follow-up is overdue.",
                    "Se il prossimo passo è scaduto, avvisa il responsabile.",
                ),
                {"type": "date_reached", "property": "followup", "offset_days": 1},
                {"type": "notify", "recipient_property": "owner"},
            ),
        ),
    ),
    "content-calendar": Preset(
        ("Content calendar", "Calendario contenuti"),
        ("Articles, posts and newsletters by date", "Articoli, post, newsletter per data"),
        (
            "Plan what goes out, where and when. The calendar uses the publication date.",
            "Cosa esce, dove e quando. Il calendario mostra la data di uscita.",
        ),
        TITLE,
        (
            Column(
                "channel",
                ("Channel", "Canale"),
                T.SELECT,
                (
                    ("Newsletter", "Newsletter"),
                    ("Social", "Social"),
                    ("Blog", "Blog"),
                ),
            ),
            Column(
                "status",
                STATUS,
                T.STATUS,
                (
                    ("Idea", "Idea"),
                    ("Writing", "In scrittura"),
                    ("Ready", "Pronto"),
                    ("Published", "Pubblicato"),
                ),
                groups=WORKFLOW,
            ),
            Column("date", ("Publication date", "Data di uscita"), T.DATE),
            Column("author", ("Author", "Autore"), T.PERSON),
            Column("link", ("Link", "Link"), T.URL),
        ),
        (
            View(("Calendar", "Calendario"), Layout.CALENDAR, date="date"),
            View(("By status", "Per stato"), Layout.BOARD, group="status"),
            View(("By channel", "Per canale"), Layout.BOARD, group="channel"),
        ),
        (
            Example(
                ("Monthly newsletter", "Newsletter del mese"),
                {"channel": 0, "status": 2, "date": 1},
            ),
            Example(
                ("Post: launch date", "Post: data del lancio"),
                {"channel": 1, "status": 1, "date": 4},
            ),
            Example(
                ("Article: how to migrate", "Articolo: come migrare"),
                {"channel": 2, "status": 0, "date": 9},
            ),
        ),
        (
            Suggestion(
                (
                    "Remind the author when a piece is due tomorrow and still needs work.",
                    "Il giorno prima dell'uscita, ricorda all'autore se lo stato non è Pronto.",
                ),
                {"type": "date_reached", "property": "date", "offset_days": -1},
                {"type": "notify", "recipient_property": "author"},
                (("status", "is_any_of", [0, 1]),),
            ),
        ),
    ),
    "okrs": Preset(
        ("OKRs", "OKR"),
        ("Objectives and key results", "Obiettivi e risultati chiave"),
        (
            "Quarterly objectives and their key results, with progress and status.",
            "Obiettivi del trimestre e i loro risultati chiave, con avanzamento e stato.",
        ),
        ("Name", "Nome"),
        (
            Column(
                "type",
                ("Type", "Tipo"),
                T.SELECT,
                (
                    ("Objective", "Obiettivo"),
                    ("Key result", "Risultato chiave"),
                ),
            ),
            Column("quarter", ("Quarter", "Trimestre"), T.DATE),
            Column("owner", OWNER, T.PERSON),
            Column("progress", ("Progress", "Avanzamento"), T.NUMBER, config={"format": "percent"}),
            Column(
                "status",
                STATUS,
                T.STATUS,
                (
                    ("On track", "In linea"),
                    ("At risk", "A rischio"),
                    ("Off track", "Fuori strada"),
                ),
                groups=("to_do", "in_progress", "in_progress"),
            ),
            Column("objective", ("Objective", "Obiettivo"), T.RELATION),
        ),
        (
            View(("By quarter", "Per trimestre"), sort="quarter"),
            View(("At risk", "A rischio"), Layout.LIST, filter=("status", "is_any_of", [1, 2])),
        ),
        (
            Example(
                ("Bring 112 customers onto the platform", "Portare 112 clienti sulla piattaforma"),
                {"type": 0, "progress": 0.34, "status": 1, "quarter": 30},
            ),
            Example(
                ("Migrate all custom price lists", "Migrare tutti i listini personalizzati"),
                {"type": 1, "progress": 0.66, "status": 0, "quarter": 30},
            ),
            Example(
                ("Raise customer NPS above 40", "Portare l'NPS dei clienti sopra 40"),
                {"type": 1, "progress": 0.20, "status": 0, "quarter": 30},
            ),
        ),
        (
            Suggestion(
                (
                    "Every Friday, ask each owner for a progress update.",
                    "Ogni venerdì, chiedi a ogni responsabile l'avanzamento.",
                ),
                {"type": "schedule", "every": "weekly", "weekday": "friday"},
                {"type": "notify", "recipient_property": "owner"},
            ),
        ),
    ),
}
