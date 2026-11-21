"""Types shared by memory operations and their API schemas."""

from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class AudienceChange:
    """How many people can read an item before and after a level change."""

    from_level_rank: int
    to_level_rank: int
    before: int
    after: int

    @property
    def gained(self) -> int:
        return self.after - self.before


class ReviewDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class UpsertOutcome(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    # Same content as stored.
    UNCHANGED = "unchanged"
    # Older than what is stored: ignored.
    STALE = "stale"
