"""Agent guides: what the people of an instance and of a project tell the agents working there.

There are two: the guide of the instance, written by an instance admin, and the guide of a
project, written by the admins of the project. Each is Markdown with the directives of a page
(``syna.pages.markdown``) and is edited in settings with the page editor, which sends its
ProseMirror JSON. A guide is a setting, not a page: the instance's lives in the instance
settings (key ``agent_guide``), a project's in ``projects.agent_guide``, and nothing indexes
either for search or the memory. Every person reads the guide of the instance, and whoever
reaches a project reads its guide.

The MCP server sends the guide of the instance with its instructions, and the guide of a
project with the first result of a call that works in that project (``syna.mcp.guides``).
"""

from typing import Any

from fastapi import status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from syna.errors import ApiError
from syna.instance import settings as instance_settings
from syna.pages.markdown import markdown_to_page_content, page_content_to_markdown

# A guide is read by every agent that starts working: short enough to stay cheap.
MAX_LENGTH = 8_000
INSTANCE_KEY = "agent_guide"


class AgentGuideOut(BaseModel):
    markdown: str = Field(description="The guide as agents read it; empty when there is none.")
    content: dict[str, Any] = Field(
        description="The same guide as ProseMirror JSON, for the editor."
    )
    max_length: int = Field(default=MAX_LENGTH, description="The longest Markdown a guide may be.")


class AgentGuideUpdate(BaseModel):
    """The new guide: exactly one of ``content`` and ``markdown``; empty clears it."""

    content: dict[str, Any] | None = Field(
        default=None, description="ProseMirror JSON of the page editor."
    )
    markdown: str | None = Field(default=None, description="Markdown with the page directives.")

    @model_validator(mode="after")
    def _one_form(self) -> "AgentGuideUpdate":
        if (self.content is None) == (self.markdown is None):
            raise ValueError("Give exactly one of content and markdown")
        return self


def guide_out(markdown: str) -> AgentGuideOut:
    return AgentGuideOut(markdown=markdown, content=markdown_to_page_content(markdown))


def markdown_of(update: AgentGuideUpdate) -> str:
    """The Markdown to keep for ``update``, checked against :data:`MAX_LENGTH`."""
    if update.markdown is not None:
        # Read and written back, so it keeps only what a guide can hold.
        content = markdown_to_page_content(update.markdown)
    else:
        content = update.content
    try:
        markdown = page_content_to_markdown(content, directives=True).strip()
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "agent_guide.invalid",
            "The content is not a document of the page editor",
        ) from None
    if len(markdown) > MAX_LENGTH:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "agent_guide.too_long",
            f"A guide holds at most {MAX_LENGTH} characters of Markdown",
            params={"max_length": MAX_LENGTH, "length": len(markdown)},
        )
    return markdown


async def instance_guide(session: AsyncSession) -> str:
    value = await instance_settings.get_value(session, INSTANCE_KEY)
    return value if isinstance(value, str) else ""


async def set_instance_guide(session: AsyncSession, markdown: str) -> None:
    if markdown:
        await instance_settings.set_value(session, INSTANCE_KEY, markdown)
    else:
        await instance_settings.delete_value(session, INSTANCE_KEY)
