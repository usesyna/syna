"""Inputs and outputs of the write-back actions."""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field
from syna_connector_sdk import ItemType, Target

from .config import TeamKey

#: Linear numbers priorities from 1 (urgent) to 4 (low); 0 means none.
PRIORITIES = {"none": 0, "urgent": 1, "high": 2, "medium": 3, "low": 4}


def _identifier(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]*-[1-9][0-9]*", value):
        raise ValueError("must be an issue identifier such as ENG-12")
    return value


IssueIdentifier = Annotated[str, AfterValidator(_identifier)]


class CreateIssueInput(BaseModel):
    team: TeamKey = Field(description="Key of a team of the connection, such as ENG.")
    title: str = Field(min_length=1, max_length=255, description="One line title.")
    description: str = Field(default="", description="Markdown.")
    assignee: str | None = Field(
        default=None, description="Email address of the person to assign the issue to."
    )
    labels: list[str] = Field(
        default_factory=list, description="Names of existing labels of the team or the workspace."
    )
    priority: Literal["none", "urgent", "high", "medium", "low"] | None = Field(
        default=None, description="Priority of the issue. Leave empty for the team default."
    )


class CreatedIssue(BaseModel):
    id: str
    identifier: str = Field(description="Identifier of the issue, such as ENG-12.")
    url: str = Field(description="Address of the issue in Linear.")


class AddCommentInput(BaseModel):
    issue: IssueIdentifier = Field(
        description="Identifier of the issue to comment on, such as ENG-12."
    )
    body: str = Field(min_length=1, description="Markdown.")


class AddedComment(BaseModel):
    id: str
    url: str = Field(description="Address of the comment in Linear.")


def commented(input: AddCommentInput) -> Target:
    """The issue a comment goes to, as the connection imported it."""
    return Target(metadata={"identifier": input.issue}, type=ItemType.ISSUE)
