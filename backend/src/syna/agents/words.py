"""What an agent says without its model: fixed texts, with nothing of what it read."""

_SAID: dict[str, tuple[str, str]] = {
    "budget": (
        "I stopped: my budget for this month is used up.",
        "Mi sono fermato: il mio budget di questo mese è finito.",
    ),
    "person_budget": (
        "I stopped: the agents of the person behind me have spent what they may this month.",
        "Mi sono fermato: gli agenti della persona per cui lavoro hanno speso quanto possono "
        "per questo mese.",
    ),
    "actions": (
        "I stopped: I reached the number of changes I may make in one run.",
        "Mi sono fermato: ho raggiunto il numero di modifiche che posso fare ogni volta.",
    ),
    "time": (
        "I stopped: this took longer than I may work.",
        "Mi sono fermato: serviva più tempo di quanto posso lavorare.",
    ),
    "rounds": (
        "I stopped: this needed more steps than I may take.",
        "Mi sono fermato: servivano più passaggi di quanti ne posso fare.",
    ),
    "rate": (
        "I was asked too many times in a short while. Try again later.",
        "Ho ricevuto troppe richieste in poco tempo. Riprova più tardi.",
    ),
    "stopped": ("I was stopped.", "Sono stato fermato."),
    "switched_off": ("Agents are switched off here.", "Qui gli agenti sono spenti."),
    "access_changed": (
        "I stopped: what I can read changed while I was working.",
        "Mi sono fermato: quello che posso leggere è cambiato mentre lavoravo.",
    ),
    "no_access": (
        "I cannot answer this: we do not both have access to what I work on.",
        "Non posso rispondere: non abbiamo entrambi accesso a ciò su cui lavoro.",
    ),
    "no_model": (
        "I cannot answer: the language model I work with is not configured, or takes no tools.",
        "Non posso rispondere: il modello linguistico con cui lavoro non è configurato "
        "o non sa usare strumenti.",
    ),
    "model_error": (
        "I could not answer: the language model did not reply.",
        "Non sono riuscito a rispondere: il modello linguistico non ha risposto.",
    ),
    "confidentiality": (
        "I cannot answer: this is above what may be sent to the language model.",
        "Non posso rispondere: è più riservato di ciò che si può inviare al modello linguistico.",
    ),
    "interrupted": (
        "I was interrupted before I could answer.",
        "Sono stato interrotto prima di poter rispondere.",
    ),
    "audience": (
        "I have an answer, but it uses content that not everyone here can read.",
        "Ho una risposta, ma usa contenuti che non tutti qui possono leggere.",
    ),
    "empty": (
        "I found nothing I can state with a source.",
        "Non ho trovato niente che possa affermare con una fonte.",
    ),
    # Around an answer of the model.
    "unverified": ("Not verified:", "Non verificato:"),
    "not_checked": ("This answer was not verified.", "Questa risposta non è stata verificata."),
    # Where its proposals wait.
    "proposed": (
        "Changes are proposed and wait for your confirmation.",
        "Le modifiche sono proposte e attendono la tua conferma.",
    ),
    "proposes": ("changes it proposes", "modifiche che propone"),
}


def said(language: str, key: str) -> str:
    english, italian = _SAID[key]
    return italian if language == "it" else english
