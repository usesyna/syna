"""Validation for icons selected from the standard emoji picker."""

from typing import Annotated

from emoji import is_emoji
from pydantic import AfterValidator, StringConstraints


def _standard_emoji(icon: str) -> str:
    if not is_emoji(icon):
        raise ValueError("must be a standard emoji such as 📄")
    return icon


StandardIcon = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
    AfterValidator(_standard_emoji),
]
