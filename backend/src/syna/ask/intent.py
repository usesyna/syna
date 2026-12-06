"""Direct requests to change the workspace, in the supported interface languages."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from syna.search.text import fold

# Typographic apostrophes, as keyboards of phones and editors write them.
_APOSTROPHES = str.maketrans(dict.fromkeys("\u2018\u2019\u02bc\u0060\u00b4", "'"))


def straight(text: str) -> str:
    """``text`` with its apostrophes all written as ``'``."""
    return text.translate(_APOSTROPHES)


# Syna addressed by name before the request: "Syna, please ...", "Hey @Syna ...".
_ADDRESS = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|ciao|ehi|ehy)\s+)?@?syna\b\s*")


def _words(question: str, punctuation: str) -> str:
    """The question folded, on one line, without ``punctuation`` and without Syna addressed
    by name before it."""
    text = " ".join(re.sub(punctuation, " ", fold(straight(question))).split())
    return _ADDRESS.sub("", text, count=1)


_ENGLISH = re.compile(
    r"^(?:(?:ok(?:ay)?|yes|and|then|now|please)\s+)*"
    r"(?:(?:can|could|would|will) you(?: please)?\s+|"
    r"i(?: would|'d)? (?:like|need|want) you to\s+)?"
    r"(?P<verb>create|make|write|draft|add|change|edit|update|rename|move|trash|delete|"
    r"remove|archive|restore|publish|post|send|save)\s+(?P<target>.+)"
)
_ITALIAN = re.compile(
    r"^(?:(?:ok|va bene|si|bene|e|allora|ora|per favore|per piacere)\s+)*"
    r"(?:(?:puoi|potresti|riesci a|riusciresti a|ti chiedo di|vorrei che tu)\s+)?"
    r"(?P<verb>crea(?:re)?|fai|faccia|fare|scrivi|scrivere|prepara(?:re)?|aggiungi|aggiungere|"
    r"cambia(?:re)?|modifica(?:re)?|aggiorna(?:re)?|rinomina(?:re)?|sposta(?:re)?|"
    r"elimina(?:re)?|rimuovi|rimuovere|archivia(?:re)?|ripristina(?:re)?|"
    r"pubblica(?:re)?|invia(?:re)?|salva(?:re)?)\s+(?P<target>.+)"
)
_PAGE = re.compile(r"\b(pages?|pagin[ae])\b")
_CREATION = frozenset(
    {
        "create",
        "make",
        "write",
        "draft",
        "add",
        "crea",
        "creare",
        "fai",
        "faccia",
        "fare",
        "scrivi",
        "scrivere",
        "prepara",
        "preparare",
        "aggiungi",
        "aggiungere",
    }
)

_HELP = {
    "en": (
        "I can't make that change here. Open the item in Syna and make the change there "
        "if you have edit access.",
        "I can't create pages here. Open the destination project in Syna and select New page. "
        "If you don't have edit access, ask a project editor to create the pages.",
    ),
    "it": (
        "Qui non posso apportare questa modifica. Apri l'elemento in Syna e modificalo "
        "se hai i permessi di modifica.",
        "Qui non posso creare pagine. Apri il progetto di destinazione in Syna e seleziona "
        "Nuova pagina. Se non hai i permessi di modifica, chiedi a chi può modificare il "
        "progetto di creare le pagine.",
    ),
}


# Asking Syna to remember something about the person (``remember_about_me``): what they say
# about themselves, for them alone.
_REMEMBER = re.compile(
    r"^(?:(?:ok(?:ay)?|yes|and|then|now|please|also|just|va bene|si|bene|e|allora|ora|"
    r"per favore|per piacere|anche|pure)\s+)*"
    r"(?:(?:can|could|would|will) you(?: please)?\s+|i(?: would|'d) like you to\s+|"
    r"i (?:want|need) you to\s+|(?:puoi|potresti|ti chiedo di|vorrei che tu|voglio che tu)\s+)?"
    r"(?:(?:also|please|anche|pure)\s+)*"
    r"(?:remember|keep in mind|don'?t forget|do not forget|"
    r"ricorda(?:ti|re|rti|telo|lo)?|ricordi|ricordassi|"
    r"tieni(?:lo)? (?:a mente|presente)|tenere a mente|tenga a mente|tenessi (?:a mente|presente)|"
    r"memorizza(?:re)?|memorizzi|memorizzassi|non dimenticare|non dimenticarti)\b"
)
_REMEMBER_AFTER = re.compile(
    r"\b(?:remember (?:this|that|it) about me|keep (?:it|this|that) in mind|"
    r"ricordatelo|ricordalo|tienilo a mente|tienilo presente)\b"
)


def remember_request(question: str) -> bool:
    """Whether the person asks Syna to remember something about them, in English or Italian."""
    text = _words(question, r"[,!:;.]")
    return bool(_REMEMBER.match(text) or _REMEMBER_AFTER.search(text))


# The tool of Ask that remembers something about the person (``syna.ask.proposals``).
REMEMBER_TOOL = "remember_about_me"


def remembering(question: str, steps: Iterable[Mapping[str, Any]] = ()) -> bool:
    """Whether a turn was about something the person says of themselves, for them alone:
    asked in words Syna recognises, or taken as such by the model (``AskTurn.steps``),
    proposed, refused or not."""
    return remember_request(question) or any(step.get("tool") == REMEMBER_TOOL for step in steps)


@dataclass(frozen=True, slots=True)
class ActionRequest:
    language: str = "en"
    creates_pages: bool = False

    @property
    def help(self) -> str:
        return _HELP[self.language][self.creates_pages]


def action_request(question: str) -> ActionRequest | None:
    text = _words(question, r"[,!:]")
    for language, pattern in (("en", _ENGLISH), ("it", _ITALIAN)):
        match = pattern.match(text)
        if match:
            pages = match["verb"] in _CREATION and bool(_PAGE.search(match["target"]))
            if not pages and match["verb"] in {
                "make",
                "write",
                "draft",
                "fai",
                "faccia",
                "fare",
                "scrivi",
                "scrivere",
                "prepara",
                "preparare",
            }:
                continue
            return ActionRequest(language, pages)
    return None
