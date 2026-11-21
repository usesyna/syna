"""Localized starter documents. The keys are stable across languages."""

from typing import Literal

Language = Literal["en", "it"]

BUILT_INS = {
    "meeting-notes": {
        "en": (
            "Meeting notes",
            "Agenda, decisions and next steps with owners and dates.",
            "## Meeting date\n\n**Attendees:** @people\n\n## Agenda\n\n- Topic\n- Topic\n\n"
            "## Decisions\n\nWhat we decided and why\n\n## Actions\n\n"
            "- [ ] What, who and by when\n- [ ] What, who and by when",
        ),
        "it": (
            "Verbale di riunione",
            "Ordine del giorno, decisioni e azioni con chi e quando.",
            "## Riunione del giorno\n\n**Partecipanti:** @persone\n\n## Ordine del giorno\n\n"
            "- Punto\n- Punto\n\n## Decisioni\n\nCosa abbiamo deciso e perché\n\n## Azioni\n\n"
            "- [ ] Cosa, chi, entro quando\n- [ ] Cosa, chi, entro quando",
        ),
    },
    "decision": {
        "en": (
            "Decision document",
            "Context, options, decision and review.",
            "## Context\n\n## Options\n\n## Decision\n\n## Owner and review date",
        ),
        "it": (
            "Documento di decisione",
            "Contesto, opzioni, scelta e chi la riesamina.",
            "## Contesto\n\n## Opzioni\n\n## Decisione\n\n## Responsabile e data di riesame",
        ),
    },
    "retrospective": {
        "en": (
            "Retrospective",
            "What went well, what did not, and what to change.",
            "## What went well\n\n## What did not go well\n\n## What we will change",
        ),
        "it": (
            "Retrospettiva",
            "Cosa è andato bene, cosa no, cosa cambiamo.",
            "## Cosa è andato bene\n\n## Cosa non è andato bene\n\n## Cosa cambiamo",
        ),
    },
    "incident": {
        "en": (
            "Incident postmortem",
            "Timeline, impact, causes and remediation.",
            "## Summary\n\n## Timeline\n\n## Impact\n\n## Root causes\n\n## Follow-up",
        ),
        "it": (
            "Post-mortem di un incidente",
            "Cronologia, impatto, cause e rimedi.",
            "## Sintesi\n\n## Cronologia\n\n## Impatto\n\n## Cause\n\n## Rimedi",
        ),
    },
    "project": {
        "en": (
            "Project one-pager",
            "Goal, scope, people and dates.",
            "## Goal\n\n## Scope\n\n## People\n\n## Milestones",
        ),
        "it": (
            "One-pager di progetto",
            "Obiettivo, perimetro, persone, date.",
            "## Obiettivo\n\n## Perimetro\n\n## Persone\n\n## Tappe",
        ),
    },
    "launch": {
        "en": (
            "Launch plan",
            "Messaging, dates, risks and next steps.",
            "## Goals and messaging\n\n## Timeline\n\n## Risks\n\n## Next steps\n\n- [ ] Action",
        ),
        "it": (
            "Piano di lancio",
            "Messaggi, date, rischi e prossimi passi.",
            "## Obiettivi e messaggi\n\n## Date\n\n## Rischi\n\n## Prossimi passi\n\n- [ ] Azione",
        ),
    },
    "onboarding": {
        "en": (
            "New hire onboarding",
            "First week, access and people to meet.",
            "## First week\n\n- [ ] Set up access\n- [ ] Meet the team\n\n## Useful resources",
        ),
        "it": (
            "Onboarding di un collega",
            "Prima settimana, accessi, persone da conoscere.",
            "## Prima settimana\n\n- [ ] Configurare gli accessi\n- [ ] Conoscere il team\n\n"
            "## Risorse utili",
        ),
    },
    "supplier": {
        "en": (
            "Supplier brief",
            "What is needed, when, and at what cost.",
            "## Deliverables\n\n## Requirements\n\n## Deadline\n\n## Budget",
        ),
        "it": (
            "Brief per un fornitore",
            "Cosa serve, entro quando, a che prezzo.",
            "## Consegne\n\n## Requisiti\n\n## Scadenza\n\n## Budget",
        ),
    },
}
