"""Inputs and outputs of the write-back actions."""

from pydantic import BaseModel, Field
from syna_connector_sdk import ItemType, Target

from .config import Repository


class CreateIssueInput(BaseModel):
    repository: Repository = Field(
        description="Repository of the connection to create the issue in, as owner/name."
    )
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(default="", description="Description of the issue, in Markdown.")
    labels: list[str] = Field(default_factory=list, description="Names of existing labels.")


class CreatedIssue(BaseModel):
    number: int
    url: str = Field(description="Address of the issue on GitHub.")


class AddCommentInput(BaseModel):
    repository: Repository = Field(description="Repository of the connection, as owner/name.")
    number: int = Field(ge=1, description="Number of the issue or pull request to comment on.")
    body: str = Field(min_length=1, description="Text of the comment, in Markdown.")


class AddedComment(BaseModel):
    id: int
    url: str = Field(description="Address of the comment on GitHub.")


def commented(input: AddCommentInput) -> list[Target]:
    """The issue or pull request a comment goes to, as the connection imported it."""
    found = {"repository": input.repository, "number": input.number}
    return [Target(metadata=found, type=kind) for kind in (ItemType.ISSUE, ItemType.PULL_REQUEST)]
