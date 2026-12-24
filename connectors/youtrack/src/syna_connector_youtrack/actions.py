"""Inputs and outputs of the write-back actions."""

import re
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field
from syna_connector_sdk import ItemType, Target

from .config import ProjectShortName


def _issue_id(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"[^\W\d]\w*-[1-9][0-9]*", value):
        raise ValueError("must be an issue ID such as ABC-12")
    return value


IssueId = Annotated[str, AfterValidator(_issue_id)]


class CreateIssueInput(BaseModel):
    project: ProjectShortName = Field(
        description="Short name of a project of the connection, such as ABC."
    )
    summary: str = Field(min_length=1, max_length=255, description="One line title.")
    description: str = Field(default="", description="Markdown.")


class CreatedIssue(BaseModel):
    id: str
    key: str = Field(description="ID of the issue, such as ABC-12.")
    url: str = Field(description="Address of the issue in YouTrack.")


class AddCommentInput(BaseModel):
    issue: IssueId = Field(description="ID of the issue to comment on, such as ABC-12.")
    text: str = Field(min_length=1, description="Markdown.")


class AddedComment(BaseModel):
    id: str
    url: str = Field(description="Address of the commented issue in YouTrack.")


def commented(input: AddCommentInput) -> Target:
    """The issue a comment goes to, as the connection imported it."""
    return Target(metadata={"key": input.issue}, type=ItemType.ISSUE)
