"""Conversion of Slack message text (mrkdwn) to readable Markdown.

Slack stores mentions, links and channel references as ``<...>`` tokens and escapes ``&``,
``<`` and ``>``. The result of this module reads well on its own, without Slack: people and
channels by name, links as Markdown, emoji as characters, code left untouched.
"""

import re
from collections.abc import Mapping

_CODE = re.compile(r"(```.*?```|`[^`\n]+`)", re.DOTALL)
_TOKEN = re.compile(r"<([^<>\n]+)>")
_USER = re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^<>]*)?>")
_BOLD = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
_STRIKE = re.compile(r"(?<![\w~])~(?=\S)([^~\n]+?)(?<=\S)~(?![\w~])")
_EMOJI = re.compile(r"(?<![\w:]):([a-z0-9+\-][a-z0-9_+\-]*):(?![\w])")
_SKIN_TONE = re.compile(r"::skin-tone-[2-6]")
_BULLET = re.compile(r"^([ \t]*)[•◦▪▫]\s*", re.MULTILINE)
_PLACEHOLDER = re.compile("\x00(\\d+)\x00")

_EMOJI_NAMES = {
    "+1": "👍",
    "thumbsup": "👍",
    "-1": "👎",
    "thumbsdown": "👎",
    "smile": "😄",
    "smiley": "😃",
    "grinning": "😀",
    "grin": "😁",
    "joy": "😂",
    "laughing": "😆",
    "wink": "😉",
    "blush": "😊",
    "slightly_smiling_face": "🙂",
    "upside_down_face": "🙃",
    "heart_eyes": "😍",
    "thinking_face": "🤔",
    "neutral_face": "😐",
    "disappointed": "😞",
    "cry": "😢",
    "sob": "😭",
    "scream": "😱",
    "sweat_smile": "😅",
    "sunglasses": "😎",
    "wave": "👋",
    "clap": "👏",
    "raised_hands": "🙌",
    "pray": "🙏",
    "ok_hand": "👌",
    "muscle": "💪",
    "eyes": "👀",
    "fire": "🔥",
    "tada": "🎉",
    "rocket": "🚀",
    "star": "⭐",
    "sparkles": "✨",
    "heart": "❤️",
    "broken_heart": "💔",
    "100": "💯",
    "white_check_mark": "✅",
    "heavy_check_mark": "✔️",
    "x": "❌",
    "warning": "⚠️",
    "no_entry": "⛔",
    "question": "❓",
    "exclamation": "❗",
    "bulb": "💡",
    "memo": "📝",
    "bug": "🐛",
    "lock": "🔒",
    "key": "🔑",
    "calendar": "📆",
    "hourglass": "⌛",
    "alarm_clock": "⏰",
    "pushpin": "📌",
    "link": "🔗",
    "email": "📧",
    "phone": "☎️",
    "coffee": "☕",
    "pizza": "🍕",
    "beers": "🍻",
    "sun": "☀️",
    "rainbow": "🌈",
    "boom": "💥",
    "zap": "⚡",
    "construction": "🚧",
    "chart_with_upwards_trend": "📈",
    "arrow_right": "➡️",
    "point_right": "👉",
    "white_circle": "⚪",
    "red_circle": "🔴",
    "large_green_circle": "🟢",
}


def user_ids(text: str) -> set[str]:
    """Identifiers of the people a message mentions, so their names can be read up front."""
    return {match.group(1) for match in _USER.finditer(text)}


def to_markdown(
    text: str, users: Mapping[str, str] | None = None, channels: Mapping[str, str] | None = None
) -> str:
    """Readable Markdown for a Slack message.

    ``users`` and ``channels`` map identifiers to the names shown instead of ``<@U123>`` and
    ``<#C123>``; an unknown person is shown as a generic mention rather than as an id.
    """
    users = users or {}
    channels = channels or {}
    out: list[str] = []
    for index, part in enumerate(_CODE.split(text)):
        # The split keeps the code spans at odd positions.
        out.append(_unescape(part) if index % 2 else _prose(part, users, channels))
    return _BULLET.sub(r"\1- ", "".join(out)).strip()


def _prose(text: str, users: Mapping[str, str], channels: Mapping[str, str]) -> str:
    tokens: list[str] = []

    def hold(match: re.Match[str]) -> str:
        tokens.append(_token(match.group(1), users, channels))
        return f"\x00{len(tokens) - 1}\x00"

    held = _TOKEN.sub(hold, text)
    held = _SKIN_TONE.sub("", held)
    held = _BOLD.sub(r"**\1**", held)
    held = _STRIKE.sub(r"~~\1~~", held)
    held = _EMOJI.sub(_emoji, held)
    held = _unescape(held)
    return _PLACEHOLDER.sub(lambda match: tokens[int(match.group(1))], held)


def _token(body: str, users: Mapping[str, str], channels: Mapping[str, str]) -> str:
    target, _, label = body.partition("|")
    label = _unescape(label)
    kind = target[:1]
    if kind == "@":
        return "@" + (users.get(target[1:]) or label or "someone")
    if kind == "#":
        return "#" + (label or channels.get(target[1:]) or "channel")
    if kind == "!":
        command = target[1:].split("^")[0]
        if command in ("here", "channel", "everyone"):
            return f"@{command}"
        return label or ("@group" if command == "subteam" else "")
    target = _unescape(target)
    if target.startswith("mailto:"):
        return label or target.removeprefix("mailto:")
    if label and label != target:
        return f"[{label}]({target})"
    return target


def _emoji(match: re.Match[str]) -> str:
    name = match.group(1)
    return _EMOJI_NAMES.get(name) or f"({name.replace('_', ' ').replace('-', ' ')})"


def _unescape(text: str) -> str:
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
