"""The few words and signs the import adds of its own, or draws in another way."""

import re

_PHRASES = {
    "en": {
        "macro": "[Confluence macro not carried over: {title}]",
        "macro_named": "[Confluence macro not carried over: {title}, “{name}”]",
        "condition": "[Part of the page that only some people could read, not carried over]",
        "image": "[Image not found: {name}]",
        "image_unnamed": "[Image not found]",
        "file": "[File not found: {name}]",
        "expand": "Click here to expand…",
        "hidden": "Hidden on the original page",
        "scroll_only": "Only in exports of the original page",
        "someone": "unknown user",
        "redirect": "This page led to:",
        "lane": "Lane",
        "item": "Item",
        "start": "Start",
        "duration": "Duration",
        "description": "Description",
        "source": "Source",
    },
    "it": {
        "macro": "[Macro di Confluence non trasferita: {title}]",
        "macro_named": "[Macro di Confluence non trasferita: {title}, “{name}”]",
        "condition": "[Parte della pagina leggibile solo da alcune persone, non trasferita]",
        "image": "[Immagine non trovata: {name}]",
        "image_unnamed": "[Immagine non trovata]",
        "file": "[File non trovato: {name}]",
        "expand": "Fai clic qui per espandere…",
        "hidden": "Nascosto nella pagina originale",
        "scroll_only": "Solo nelle esportazioni della pagina originale",
        "someone": "utente sconosciuto",
        "redirect": "Questa pagina portava a:",
        "lane": "Corsia",
        "item": "Voce",
        "start": "Inizio",
        "duration": "Durata",
        "description": "Descrizione",
        "source": "Sorgente",
    },
}


def phrase(key: str, language: str = "en", **values: str) -> str:
    found = _PHRASES.get(language, _PHRASES["en"])[key]
    for name, value in values.items():
        found = found.replace(f"{{{name}}}", value)
    return found


# The emoticons of Confluence by the name they have in a page.
EMOTICONS = {
    "smile": "🙂",
    "sad": "🙁",
    "cheeky": "😛",
    "laugh": "😀",
    "wink": "😉",
    "thumbs-up": "👍",
    "thumbs-down": "👎",
    "information": "\u2139\ufe0f",
    "tick": "✅",
    "cross": "❌",
    "warning": "⚠️",
    "plus": "\u2795",
    "minus": "\u2796",
    "question": "❓",
    "light-on": "💡",
    "light-off": "💡",
    "yellow-star": "⭐",
    "red-star": "⭐",
    "green-star": "⭐",
    "blue-star": "⭐",
    "heart": "❤️",
    "broken-heart": "💔",
    "flag": "🚩",
    "flag-off": "🏳️",
}

# What the name of a small picture says it is, without the words that say how it looks. The files
# Confluence draws its emoticons with have names of their own: "check" for the tick.
_SIGNS = {
    **{name.replace("-", ""): sign for name, sign in EMOTICONS.items()},
    **dict.fromkeys(("check", "checked", "yes", "ok", "done", "success"), "✅"),
    **dict.fromkeys(("error", "x", "no", "fail", "failed", "wrong"), "❌"),
    **dict.fromkeys(("warn", "alert", "caution", "attention"), "⚠️"),
    **dict.fromkeys(("info", "i"), "\u2139\ufe0f"),
    **dict.fromkeys(("help",), "❓"),
    **dict.fromkeys(("exclamation", "important"), "❗"),
    **dict.fromkeys(("add",), "\u2795"),
    **dict.fromkeys(("forbidden",), "\u2796"),
    **dict.fromkeys(("lightbulb", "lightbulbon", "lightbulboff", "bulb", "idea"), "💡"),
    **dict.fromkeys(("star", "favourite", "favorite"), "⭐"),
    **dict.fromkeys(("thumbup", "like"), "👍"),
    **dict.fromkeys(("thumbdown", "dislike"), "👎"),
    **dict.fromkeys(("biggrin",), "😀"),
    **dict.fromkeys(("tongue",), "😛"),
}
_LOOKS = re.compile(
    r"icons?|ico|small|mini|tiny|sign|symbol|mark|circle|round|emoticons?|emoji|img|image|px|green"
    r"|red|yellow|blue|gr[ae]y|orange|black|white|atlassian"
)
_FILE_END = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|bmp|ico)$", re.IGNORECASE)
_NAME_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+")


def sign_of(name: str) -> str | None:
    """The character for an emoticon or a small picture whose name tells what it is, such as
    "tick", "icon-check-16x16.png" or ":cross_mark:"."""
    name = re.sub(r"(?<!\d)\d++x\d+", " ", _FILE_END.sub("", name.strip()))
    words = [word.lower() for word in _NAME_WORD.findall(name)]
    said = "".join(word for word in words if not _LOOKS.fullmatch(word))
    return _SIGNS.get(said) or _SIGNS.get(said.removesuffix("mark"))


_ABOVE = str.maketrans("0123456789+-=()niª", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱª")
_BELOW = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_WITH_ABOVE = frozenset("0123456789+-=()ni ")
_WITH_BELOW = frozenset("0123456789+-=() ")


def raised(text: str, *, below: bool = False) -> str | None:
    """Superscript or subscript in characters of its own; None when some have none."""
    if not text or set(text) - (_WITH_BELOW if below else _WITH_ABOVE):
        return None
    return text.translate(_BELOW if below else _ABOVE)
