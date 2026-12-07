"""Agent guides: what the people of an instance and of a project tell the agents working there.

There are two: the guide of the instance, written by an instance admin, and the guide of a
project, written by the admins of the project. Before both comes the base guide, the same on
every instance and shipped with the code (``syna.agent_base_guide``): it is not written here
and does not count against :data:`MAX_LENGTH`. Each is Markdown with the directives of a page
(``syna.pages.markdown``) and is edited in settings with the page editor, which sends its
ProseMirror JSON. A guide is a setting, not a page: the instance's lives in the instance
settings (key ``agent_guide``), a project's in ``projects.agent_guide``, and nothing indexes
either for search or the memory. Every person reads the guide of the instance, and whoever
reaches a project reads its guide. Who changed a guide last, and when, is kept with it (the
instance's under ``agent_guide_edited``) and shown only to those who may change it.

The MCP server sends the guide of the instance through ``get_agent_guide``, after the base
guide, and its instructions point there; it sends the guide of a project with the first result
of a call that works in that project (``syna.mcp.guides``).
"""

import uuid
from datetime import UTC, datetime
from typing import Any, NamedTuple

from fastapi import status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.agent_base_guide import BASE_GUIDE
from syna.auth.models import User
from syna.errors import ApiError
from syna.instance import settings as instance_settings
from syna.instance.models import InstanceSetting
from syna.pages.markdown import markdown_to_page_content, page_content_to_markdown

# A guide is read by every agent that starts working: short enough to stay cheap.
MAX_LENGTH = 8_000
INSTANCE_KEY = "agent_guide"
# Who changed the guide of the instance last, and when: {"user_id": ..., "at": ...}.
INSTANCE_EDITED_KEY = "agent_guide_edited"
# What a replacement may hold before it is converted: Markdown, and the characters, nodes and
# depth of a document of the editor (each block of a short guide carries its id and props).
MAX_INPUT_LENGTH = 4 * MAX_LENGTH
MAX_CONTENT_CHARACTERS = 64 * MAX_LENGTH
MAX_CONTENT_NODES = 20_000
MAX_CONTENT_DEPTH = 64


class AgentGuideEditor(BaseModel):
    user_id: uuid.UUID
    name: str | None = Field(description="Null when the account no longer exists.")


class AgentGuideOut(BaseModel):
    markdown: str = Field(description="The guide as agents read it; empty when there is none.")
    content: dict[str, Any] = Field(
        description="The same guide as ProseMirror JSON, for the editor."
    )
    max_length: int = Field(default=MAX_LENGTH, description="The longest Markdown a guide may be.")
    edited_at: datetime | None = Field(
        default=None, description="When the guide last changed; null when that is not known."
    )
    edited_by: AgentGuideEditor | None = Field(
        default=None, description="Who changed it last: only for those who may change it."
    )


class AgentGuideText(BaseModel):
    """A guide that is not kept as it is shown: the base guide, or a draft converted."""

    markdown: str = Field(description="The text as agents read it.")
    content: dict[str, Any] = Field(description="The same text as ProseMirror JSON.")
    length: int = Field(description="The characters of the Markdown.")


class AgentGuideProject(BaseModel):
    """A project with a guide of its own."""

    project_id: uuid.UUID
    project_name: str
    project_slug: str
    workspace_id: uuid.UUID
    workspace_name: str
    workspace_slug: str
    length: int = Field(description="The characters of its guide.")
    edited_at: datetime | None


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


def guide_out(
    markdown: str,
    edited_at: datetime | None = None,
    edited_by: AgentGuideEditor | None = None,
) -> AgentGuideOut:
    return AgentGuideOut(
        markdown=markdown,
        content=markdown_to_page_content(markdown),
        edited_at=edited_at,
        edited_by=edited_by,
    )


def text_out(markdown: str) -> AgentGuideText:
    return AgentGuideText(
        markdown=markdown, content=markdown_to_page_content(markdown), length=len(markdown)
    )


def base_guide() -> str:
    return BASE_GUIDE.strip()


async def editor(session: AsyncSession, user_id: uuid.UUID | None) -> AgentGuideEditor | None:
    if user_id is None:
        return None
    name = await session.scalar(select(User.name).where(User.id == user_id))
    return AgentGuideEditor(user_id=user_id, name=name)


def _invalid() -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "agent_guide.invalid",
        "The content is not a document of the page editor",
    )


def _too_long(length: int | None = None) -> ApiError:
    params: dict[str, Any] = {"max_length": MAX_LENGTH}
    if length is not None:
        params["length"] = length
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "agent_guide.too_long",
        f"A guide holds at most {MAX_LENGTH} characters of Markdown",
        params=params,
    )


# The nodes that hold blocks, and what each holds: a document its groups, a group its blocks
# and column lists, a column list its columns, a column its blocks.
_HOLDS = {
    "doc": ("blockGroup",),
    "blockGroup": ("blockContainer", "columnList"),
    "columnList": ("column",),
    "column": ("blockContainer",),
}


# The nodes that only hold other nodes: never text, and never inside a block.
_STRUCTURE = (*_HOLDS, "blockContainer")


def _attribute_characters(attrs: dict[str, Any] | None) -> int:
    return sum(len(value) for value in (attrs or {}).values() if isinstance(value, str))


def _mark_characters(marks: Any) -> int:
    """The characters of the marks of a text, a link's address included."""
    if not isinstance(marks, list):
        raise _invalid()
    characters = 0
    for mark in marks:
        if not isinstance(mark, dict) or not isinstance(mark.get("type"), str):
            raise _invalid()
        attrs = mark.get("attrs", {})
        if not isinstance(attrs, dict | None):
            raise _invalid()
        characters += _attribute_characters(attrs)
    return characters


def _table_cells(table: dict[str, Any]) -> int:
    """The cells a table is written with: every row as wide as the widest one."""
    rows = [row for row in table.get("content", []) if isinstance(row, dict)]
    widths = [len(row["content"]) for row in rows if isinstance(row.get("content"), list)]
    return len(rows) * max(widths, default=0)


def check_content(content: Any) -> int:
    """Refuse a document that is not one of the page editor, or is too large to convert:
    a block outside a group, or text that is not a text node, would read as nothing and
    clear the guide. A table counts every cell it is written with, since its rows are
    padded to the widest. Returns the characters of its text."""
    nodes = characters = written = cells = 0
    stack: list[tuple[Any, str | None, int]] = [(content, None, 1)]
    while stack:
        node, parent, depth = stack.pop()
        nodes += 1
        if nodes > MAX_CONTENT_NODES or depth > MAX_CONTENT_DEPTH:
            raise _too_long()
        if not isinstance(node, dict) or not isinstance(node.get("type"), str):
            raise _invalid()
        kind = node["type"]
        children = node.get("content", [])
        attrs = node.get("attrs", {})
        if not isinstance(children, list) or not isinstance(attrs, dict | None):
            raise _invalid()
        characters += _attribute_characters(attrs) + _mark_characters(node.get("marks", []))
        if kind == "text":
            # Only a text node holds text, inside a block and with nothing in it.
            text = node.get("text")
            if not isinstance(text, str) or children or parent in _STRUCTURE:
                raise _invalid()
            characters += len(text)
            written += len(text.strip())
        elif "text" in node:
            raise _invalid()
        if kind == "table":
            cells += _table_cells(node)
        if characters > MAX_CONTENT_CHARACTERS or cells > MAX_CONTENT_NODES:
            raise _too_long()
        if parent is None and kind != "doc":
            raise _invalid()
        if parent in _HOLDS and kind not in _HOLDS[parent]:
            raise _invalid()
        if parent is not None and parent not in _STRUCTURE and kind in _STRUCTURE:
            raise _invalid()
        if kind == "blockContainer":
            types = [child.get("type") if isinstance(child, dict) else None for child in children]
            blocks = [each for each in types if each != "blockGroup"]
            if len(blocks) != 1 or len(types) - len(blocks) > 1 or blocks[0] in _HOLDS:
                raise _invalid()
        stack.extend((child, kind, depth + 1) for child in children)
    return written


def converted(update: AgentGuideUpdate) -> str:
    """The Markdown ``update`` reads as, up to :data:`MAX_INPUT_LENGTH`: what a preview shows,
    and read again into a document only when it is that short."""
    if update.markdown is not None:
        if len(update.markdown) > MAX_INPUT_LENGTH:
            raise _too_long(len(update.markdown))
        # Read and written back, so it keeps only what a guide can hold.
        content = markdown_to_page_content(update.markdown)
        written = 0
    else:
        written = check_content(update.content)
        content = update.content
    try:
        markdown = page_content_to_markdown(content, directives=True).strip()
    except (AttributeError, KeyError, TypeError, ValueError):
        raise _invalid() from None
    if written and not markdown:
        # Text that reads as nothing: a document the conversion does not understand.
        raise _invalid()
    if len(markdown) > MAX_INPUT_LENGTH:
        raise _too_long(len(markdown))
    return markdown


def markdown_of(update: AgentGuideUpdate) -> str:
    """The Markdown to keep for ``update``, checked against :data:`MAX_LENGTH`."""
    markdown = converted(update)
    if len(markdown) > MAX_LENGTH:
        raise _too_long(len(markdown))
    return markdown


async def instance_guide(session: AsyncSession) -> str:
    value = await instance_settings.get_value(session, INSTANCE_KEY)
    return value if isinstance(value, str) else ""


class InstanceGuide(NamedTuple):
    """The guide of the instance with when it changed last and who changed it."""

    markdown: str
    edited_at: datetime | None
    edited_by: uuid.UUID | None


def _edited(value: Any) -> tuple[datetime | None, uuid.UUID | None]:
    if not isinstance(value, dict):
        return None, None
    try:
        at = datetime.fromisoformat(value["at"])
        user_id = uuid.UUID(value["user_id"]) if value.get("user_id") else None
    except (KeyError, TypeError, ValueError):
        return None, None
    return at, user_id


async def instance_guide_state(session: AsyncSession) -> InstanceGuide:
    """The guide of the instance and its last change, read together: a save in between
    never pairs one guide with the change of another."""
    rows = await session.execute(
        select(InstanceSetting.key, InstanceSetting.value).where(
            InstanceSetting.key.in_((INSTANCE_KEY, INSTANCE_EDITED_KEY))
        )
    )
    values = dict(rows.tuples().all())
    markdown = values.get(INSTANCE_KEY)
    return InstanceGuide(
        markdown if isinstance(markdown, str) else "", *_edited(values.get(INSTANCE_EDITED_KEY))
    )


async def set_instance_guide(
    session: AsyncSession, markdown: str, user_id: uuid.UUID
) -> InstanceGuide:
    """Keep ``markdown`` as the guide of the instance, changed now by ``user_id``."""
    if markdown:
        await instance_settings.set_value(session, INSTANCE_KEY, markdown)
    else:
        await instance_settings.delete_value(session, INSTANCE_KEY)
    at = datetime.now(UTC)
    edited = {"user_id": str(user_id), "at": at.isoformat()}
    await instance_settings.set_value(session, INSTANCE_EDITED_KEY, edited)
    return InstanceGuide(markdown, at, user_id)
