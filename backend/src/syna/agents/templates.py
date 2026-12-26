"""The ready examples: agents an admin starts from. Created off, like any other."""

from decimal import Decimal

from syna.agents.schemas import AgentSchedule, AgentTemplateOut
from syna.auth.schemas import Language

TEMPLATES: tuple[AgentTemplateOut, ...] = (
    AgentTemplateOut(
        key="weekly_summary",
        name="Weekly summary",
        description="Every Friday, writes what changed in the project during the week.",
        avatar="🗞️",
        instructions=(
            "Look at what changed in the last seven days in the projects you read: pages, rows "
            "of databases and items added to the memory.\n\n"
            "Write one new page titled “Week of” followed by the date of the Monday, with three "
            "sections: What was done, What was decided, What is open. Use short bullet points, "
            "one fact each, with its source. Leave a section out when there is nothing for it.\n\n"
            "If a page for this week exists already, update it instead of making another. If "
            "nothing changed, write nothing."
        ),
        abilities=["pages", "databases", "write_pages"],
        schedule=AgentSchedule(every="weekly", time="17:00", weekday="friday", time_zone="UTC"),
        monthly_budget_usd=Decimal(5),
        max_actions=2,
    ),
    AgentTemplateOut(
        key="late_tasks",
        name="Late tasks",
        description="Every morning, reminds a channel of the tasks past their date.",
        avatar="⏰",
        instructions=(
            "Find the tasks whose due date has passed and that are not done, in the task "
            "databases of the projects you read.\n\n"
            "Post one message in the channel you were added to: one line for each late task with "
            "its name, who it is assigned to, how many days late it is, and its source. The "
            "latest first, at most fifteen, then how many are left.\n\n"
            "Do not change the tasks. If nothing is late, post nothing."
        ),
        abilities=["pages", "databases", "conversations", "post_messages"],
        schedule=AgentSchedule(every="daily", time="08:30", time_zone="UTC"),
        monthly_budget_usd=Decimal(5),
        max_actions=1,
    ),
    AgentTemplateOut(
        key="page_keeper",
        name="Page keeper",
        description="Keeps one page in step with what the rest of the project says.",
        avatar="🧭",
        instructions=(
            "Keep this page up to date: (paste the link of the page here).\n\n"
            "Read the page, then search the project for what changed since: decisions, dates, "
            "people, numbers. Where the page says something that is no longer true, or misses "
            "something that belongs in it, change that line and give its source.\n\n"
            "Keep the structure and the words people wrote. Do not touch what you cannot verify. "
            "If the page is right as it is, change nothing."
        ),
        abilities=["pages", "databases", "write_pages"],
        schedule=AgentSchedule(every="weekly", time="07:00", weekday="monday", time_zone="UTC"),
        monthly_budget_usd=Decimal(5),
        max_actions=1,
    ),
)
KEYS = frozenset(template.key for template in TEMPLATES)

# Name, description and instructions in Italian.
_ITALIAN: dict[str, tuple[str, str, str]] = {
    "weekly_summary": (
        "Riepilogo della settimana",
        "Ogni venerdì scrive cosa è cambiato nel progetto durante la settimana.",
        "Guarda cosa è cambiato negli ultimi sette giorni nei progetti che leggi: pagine, righe "
        "dei database ed elementi aggiunti alla memoria.\n\n"
        "Scrivi una sola pagina nuova intitolata “Settimana del” seguito dalla data del lunedì, "
        "con tre sezioni: Cosa è stato fatto, Cosa è stato deciso, Cosa resta aperto. Usa punti "
        "elenco brevi, un fatto ciascuno, con la sua fonte. Lascia fuori una sezione quando non "
        "c'è niente da dire.\n\n"
        "Se la pagina di questa settimana esiste già, aggiorna quella invece di crearne un'altra. "
        "Se non è cambiato niente, non scrivere niente.",
    ),
    "late_tasks": (
        "Attività in ritardo",
        "Ogni mattina ricorda in un canale le attività oltre la scadenza.",
        "Trova le attività con la scadenza passata e non ancora concluse, nei database delle "
        "attività dei progetti che leggi.\n\n"
        "Pubblica un solo messaggio nel canale a cui ti hanno aggiunto: una riga per ogni "
        "attività in ritardo con il nome, a chi è assegnata, di quanti giorni è in ritardo e la "
        "sua fonte. Prima le più in ritardo, al massimo quindici, poi quante ne restano.\n\n"
        "Non modificare le attività. Se niente è in ritardo, non pubblicare niente.",
    ),
    "page_keeper": (
        "Pagina aggiornata",
        "Tiene una pagina al passo con quello che dice il resto del progetto.",
        "Tieni aggiornata questa pagina: (incolla qui il link della pagina).\n\n"
        "Leggi la pagina, poi cerca nel progetto cosa è cambiato da allora: decisioni, date, "
        "persone, numeri. Dove la pagina dice qualcosa che non è più vero, o le manca qualcosa "
        "che dovrebbe esserci, cambia quella riga e indica la fonte.\n\n"
        "Mantieni la struttura e le parole scritte dalle persone. Non toccare quello che non puoi "
        "verificare. Se la pagina va bene così com'è, non cambiare niente.",
    ),
}


def templates(language: Language) -> list[AgentTemplateOut]:
    """The examples in a language: an agent works in the one of its instructions."""
    if language != "it":
        return list(TEMPLATES)
    found = []
    for template in TEMPLATES:
        name, description, instructions = _ITALIAN[template.key]
        found.append(
            template.model_copy(
                update={"name": name, "description": description, "instructions": instructions}
            )
        )
    return found
