"""Inputs and outputs of the write-back actions."""

import re
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field
from syna_connector_sdk import ItemType, Target

from .config import ProjectKey


def _issue_key(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]+-[1-9][0-9]*", value):
        raise ValueError("must be an issue key such as DOCS-12")
    return value


def _label(value: str) -> str:
    if not value or any(character.isspace() for character in value):
        raise ValueError("a label cannot be empty or contain spaces")
    return value


IssueKey = Annotated[str, AfterValidator(_issue_key)]
Label = Annotated[str, AfterValidator(_label)]


class CreateIssueInput(BaseModel):
    project: ProjectKey = Field(description="Key of a project of the connection, such as DOCS.")
    summary: str = Field(min_length=1, max_length=255, description="One line title.")
    description: str = Field(
        default="", description="Plain text; a blank line starts a new paragraph."
    )
    issue_type: str = Field(
        default="Task",
        min_length=1,
        description="Name of an issue type of the project, such as Task, Bug or Story.",
    )
    labels: list[Label] = Field(default_factory=list, description="Labels, without spaces.")


class CreatedIssue(BaseModel):
    id: str
    key: str
    url: str = Field(description="Address of the issue in Jira.")


class AddCommentInput(BaseModel):
    issue: IssueKey = Field(description="Key of the issue to comment on, such as DOCS-12.")
    body: str = Field(min_length=1, description="Plain text; a blank line starts a new paragraph.")


class AddedComment(BaseModel):
    id: str
    url: str = Field(description="Address of the comment in Jira.")


class TransitionIssueInput(BaseModel):
    issue: IssueKey = Field(description="Key of the issue to move, such as DOCS-12.")
    transition: str = Field(
        min_length=1,
        description=(
            "Name of the transition as shown on the issue (Start progress, Done...), name of "
            "the status it leads to, or id of the transition."
        ),
    )


class TransitionedIssue(BaseModel):
    key: str
    status: str = Field(description="Status of the issue after the transition.")
    url: str = Field(description="Address of the issue in Jira.")


def text_to_adf(text: str) -> dict[str, Any]:
    """A document of plain paragraphs, the simplest content Jira accepts as rich text."""
    paragraphs = []
    for block in re.split(r"\n\s*\n", text.strip()):
        content: list[dict[str, Any]] = []
        for index, line in enumerate(block.split("\n")):
            if index:
                content.append({"type": "hardBreak"})
            if line:
                content.append({"type": "text", "text": line})
        if content:
            paragraphs.append({"type": "paragraph", "content": content})
    return {"type": "doc", "version": 1, "content": paragraphs}


def issue_target(input: AddCommentInput | TransitionIssueInput) -> Target:
    """The issue an action changes, as the connection imported it."""
    return Target(metadata={"key": input.issue}, type=ItemType.ISSUE)
