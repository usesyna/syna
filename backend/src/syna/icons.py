"""Validation for icons selected from the standard emoji picker."""

from typing import Annotated

from emoji import EMOJI_DATA, STATUS
from pydantic import AfterValidator, StringConstraints


def _without_selectors(icon: str) -> str:
    return icon.replace("\ufe0e", "").replace("\ufe0f", "")


# Match the whole sequence and retain any selectors required by its canonical form.
_CANONICAL_EMOJI = {
    _without_selectors(icon): icon
    for icon, data in EMOJI_DATA.items()
    if data["status"] in (STATUS["fully_qualified"], STATUS["component"])
}
_ICON_LENGTH = StringConstraints(strip_whitespace=True, min_length=1, max_length=64)


def _standard_emoji(icon: str) -> str:
    canonical = _CANONICAL_EMOJI.get(_without_selectors(icon))
    if canonical is None:
        raise ValueError("must be a standard emoji such as 📄")
    return canonical


def _normalize_icon(icon: str) -> str:
    return _CANONICAL_EMOJI.get(_without_selectors(icon), icon)


StandardIcon = Annotated[str, _ICON_LENGTH, AfterValidator(_standard_emoji)]
Icon = Annotated[str, _ICON_LENGTH, AfterValidator(_normalize_icon)]
