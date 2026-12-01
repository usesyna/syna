"""Who may send to a workspace capture address, and what happens to mail from anyone else."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

Sender = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        min_length=3,
        max_length=320,
        pattern=r"^[^\s@]*@[^\s@]+$",
    ),
]


class EmailConfig(BaseModel):
    allowed_senders: list[Sender] = Field(
        default_factory=list,
        max_length=200,
        title="Allowed senders",
        description=(
            "Addresses that may send to this address, or whole domains such as *@example.com; "
            "*@* for anyone. Empty: no sender is known."
        ),
    )
    unknown_senders: Literal["refuse", "hold"] = Field(
        default="refuse",
        title="Other senders",
        description=(
            "Mail from a sender not in the list is refused, or held at the top level of the "
            "workspace for a person to review."
        ),
    )

    @field_validator("allowed_senders")
    @classmethod
    def _unique(cls, senders: list[str]) -> list[str]:
        return list(dict.fromkeys(senders))

    def allows(self, sender: str | None) -> bool:
        """Whether ``sender`` is in the list; ``*`` stands for any text. An empty list knows
        nobody. The part after the last ``@`` is matched on its own, so a crafted local
        part never passes for a domain."""
        if not sender:
            return False
        local, _, domain = sender.casefold().rpartition("@")
        if not local:
            return False
        return any(
            _matches(want_local, local) and _matches(want_domain, domain)
            for want_local, _, want_domain in (
                pattern.rpartition("@") for pattern in self.allowed_senders
            )
        )


def _matches(pattern: str, value: str) -> bool:
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), value) is not None
