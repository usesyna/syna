"""A whiteboard nested under a page, and pages that embed a whiteboard or views of a database.

The embedded blocks are written as the editor writes them (``whiteboard`` and
``databaseView``, see ``syna.pages.document``). In the Markdown of the data a
line that holds only ``{{whiteboard:<key>}}`` or ``{{database:<key>:<view name>}}``
becomes that block.
"""

import re
import uuid
from typing import Any

from sqlalchemy import select

from syna.databases import views
from syna.pages import document, mirror
from syna.pages import service as pages
from syna.pages.markdown import markdown_to_page_content
from syna.pages.models import Page, PageKind
from syna.sample import documents
from syna.sample.content import SampleContext, once, with_references

type Json = dict[str, Any]

_EMBED = re.compile(r"\{\{(whiteboard|database):([a-z0-9-]+)(?::([^}]+))?\}\}")
_REFERENCE = re.compile(r"\{\{(cite|page):([a-z0-9-]+)\}\}")


def titles_of(context: SampleContext) -> dict[str, str]:
    data = context.data
    return {
        **{page["key"]: page["title"] for page in data["pages"]["pages"]},
        **{spec["key"]: spec["title"] for spec in data["databases"]["databases"]},
        **{spec["key"]: spec["title"] for spec in data["tracking"]["databases"]},
        **{item["key"]: item["title"] for item in data["memory"]["ingested"]},
        **{note["key"]: note["title"] for note in data["memory"]["notes"]},
    }


def _without_missing(context: SampleContext, body: str) -> str:
    """The text with the references to pages and items this workspace lacks as plain titles."""
    titles = titles_of(context)

    def plain(match: re.Match[str]) -> str:
        kind, key = match.groups()
        known = context.pages if kind == "page" else context.items
        return match.group(0) if key in known else titles.get(key, key)

    return _REFERENCE.sub(plain, body)


async def _block(context: SampleContext, marker: re.Match[str]) -> Json:
    kind, key, view_name = marker.groups()
    if kind == "whiteboard":
        content = {"type": "whiteboard", "attrs": {"whiteboardId": str(context.pages[key])}}
    else:
        attrs: Json = {"databaseId": str(context.pages[key])}
        if view_name:
            found = await views.list_views(context.session, context.pages[key])
            attrs["viewId"] = str(next(view.id for view in found if view.name == view_name))
        content = {"type": "databaseView", "attrs": attrs}
    return {"type": "blockContainer", "attrs": {"id": str(uuid.uuid4())}, "content": [content]}


async def _embedded(context: SampleContext, node: Json) -> Json:
    """The document with each paragraph that is only an embed marker turned into its block."""
    children = []
    for child in node.get("content") or []:
        marked = None
        inner = child.get("content") or []
        if child.get("type") == "blockContainer" and len(inner) == 1:
            texts = inner[0].get("content") or []
            if inner[0].get("type") == "paragraph" and len(texts) == 1:
                marked = _EMBED.fullmatch(texts[0].get("text", ""))
        children.append(
            await _block(context, marked) if marked else await _embedded(context, child)
        )
    return {**node, "content": children} if "content" in node else node


async def _page(context: SampleContext, spec: Json) -> uuid.UUID:
    session = context.session
    persona = spec["by"]
    page = await pages.create_page(
        session,
        context.principal(persona),
        await context.access(persona, spec["project"]),
        title=spec["title"],
        kind=PageKind.DOC,
        icon=spec.get("icon"),
        parent_id=context.pages[spec["parent"]] if spec.get("parent") else None,
        level_rank=spec.get("level"),
    )
    context.pages[spec["key"]] = page.id
    parsed = markdown_to_page_content(_without_missing(context, spec["body"]).strip())
    content = with_references(await _embedded(context, parsed), context.items, context.pages)
    state = await session.scalar(select(Page.state).where(Page.id == page.id))
    doc = document.load(state)
    document.replace_content(doc, content)
    text, snapshot = document.derive(doc)
    await pages.store_content(
        session,
        page.id,
        state=doc.get_update(),
        text=text,
        snapshot=snapshot,
        editor_id=context.user(persona),
    )
    await mirror.sync_page(session, page.id)
    return page.id


async def add_nested_board(context: SampleContext) -> None:
    """A planning sketch on a whiteboard under a page of the handbook."""
    for spec in context.data["embeds"]["whiteboards"]:
        made = await once(
            context,
            f"whiteboard:{spec['key']}",
            "whiteboard",
            spec["title"],
            lambda spec=spec: documents.make_board(
                context, spec, parent_page_id=context.pages[spec["parent"]]
            ),
            projects=[spec["project"]],
            pages=[spec["parent"]],
        )
        if made is not None:
            context.pages[spec["key"]] = made


async def add_embed_pages(context: SampleContext) -> None:
    """The page that shows the whiteboard between two paragraphs, and the status page."""
    for spec in context.data["embeds"]["pages"]:
        made = await once(
            context,
            f"page:{spec['key']}",
            "page",
            spec["title"],
            lambda spec=spec: _page(context, spec),
            projects=[spec["project"]],
            pages=[spec.get("parent"), *spec.get("needs", [])],
        )
        if made is not None:
            context.pages[spec["key"]] = made
