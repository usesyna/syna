"""Inputs and outputs of the write-back actions."""

import html
import re

from pydantic import BaseModel, Field
from syna_connector_sdk import Target

from .config import SpaceKey


class CreatePageInput(BaseModel):
    space: SpaceKey = Field(description="Key of a space of the connection, such as DOCS.")
    title: str = Field(min_length=1, max_length=255, description="Title of the page.")
    body: str = Field(default="", description="Plain text; a blank line starts a new paragraph.")
    parent: str | None = Field(
        default=None,
        description=(
            "Id of the page to create it under, or its exact title in the same space. "
            "Leave empty to create the page at the top of the space."
        ),
    )


class CreatedPage(BaseModel):
    id: str
    url: str = Field(description="Address of the page in Confluence.")


class AddCommentInput(BaseModel):
    page: str = Field(pattern=r"^[0-9]+$", description="Id of the page or blog post to comment on.")
    body: str = Field(min_length=1, description="Plain text; a blank line starts a new paragraph.")


class AddedComment(BaseModel):
    id: str
    url: str = Field(description="Address of the comment in Confluence.")


def text_to_storage(text: str) -> str:
    """Plain paragraphs in the storage format, the simplest content Confluence accepts."""
    paragraphs = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [html.escape(line.strip(), quote=False) for line in block.split("\n")]
        if any(lines):
            paragraphs.append("<p>" + "<br />".join(lines) + "</p>")
    return "".join(paragraphs)


def parent_page(input: CreatePageInput) -> Target | None:
    """The page a new page goes under, as the connection imported it; None at the top."""
    if input.parent is None:
        return None
    if input.parent.isdigit():
        return Target(external_id=input.parent)
    return Target(title=input.parent, metadata={"space": input.space, "kind": "page"})


def commented(input: AddCommentInput) -> Target:
    """The page or blog post a comment goes to, as the connection imported it."""
    return Target(external_id=input.page)
