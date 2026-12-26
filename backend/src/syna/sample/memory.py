"""Memory of the sample company: notes, an uploaded file, ingested items and facts."""

import io
from typing import Any

from starlette.datastructures import Headers, UploadFile

from syna.audiences.service import create_audience
from syna.files import service as files
from syna.memory import service as memory
from syna.memory.content import Author, SourceItem
from syna.memory.models import FactOrigin, MemoryItem
from syna.sample.content import OWNER, SampleContext


async def add_notes(context: SampleContext) -> None:
    for note in context.data["memory"]["notes"]:
        item = await memory.create_note(
            context.session,
            context.principal(note["by"]),
            project_id=context.projects[note["project"]],
            title=note["title"],
            body=note["body"].strip(),
            level_rank=note.get("level"),
            labels=note.get("labels", ()),
        )
        context.items[note["key"]] = item.id


async def add_files(context: SampleContext) -> None:
    """Upload files as a person would, and extract their text at once instead of in the worker."""
    for spec in context.data["memory"]["files"]:
        data = spec["content"].lstrip().encode()
        upload = UploadFile(
            io.BytesIO(data),
            size=len(data),
            filename=spec["name"],
            headers=Headers({"content-type": spec.get("content_type", "text/markdown")}),
        )
        stored = await files.upload_files(
            context.session,
            context.principal(spec["by"]),
            context.projects[spec["project"]],
            [upload],
            level_rank=spec.get("level"),
        )
        await files.run_extraction(context.session, stored[0].file.id)
        context.items[spec["key"]] = stored[0].item.id


def _source_item(context: SampleContext, spec: dict[str, Any]) -> SourceItem:
    moment = context.when(spec["days_ago"], spec.get("at"))
    return SourceItem(
        external_id=spec.get("external_id", spec["key"]),
        type=spec["type"],
        title=spec.get("title"),
        body=spec["body"].strip(),
        url=spec.get("url"),
        author=Author(name=spec["author"]) if spec.get("author") else None,
        created_at=moment,
        updated_at=moment,
        labels=tuple(spec.get("labels", ())),
        metadata=spec.get("metadata", {}),
    )


async def add_ingested(context: SampleContext) -> None:
    """Items pushed by the company's integrations through the ingest API path."""
    session = context.session
    for spec in context.data["memory"]["ingested"]:
        result = await memory.ingest(
            session,
            context.principal(spec["by"]),
            project_id=context.projects[spec["project"]],
            item=_source_item(context, spec),
            level_rank=spec.get("level"),
            client_name=spec["client"],
        )
        item = result.item
        context.items[spec["key"]] = item.id
        if spec.get("summary"):
            await memory.set_summary(
                session, item.id, spec["summary"].strip(), of=item.content_hash
            )
        if spec.get("audience"):
            # A direct conversation: only its participants read it, whatever their role.
            people = {context.user(persona) for persona in spec["audience"]}
            audience = await create_audience(session, context.workspace.id, people)
            await memory.set_audience(session, [item.id], audience.id)


async def add_summaries(context: SampleContext) -> None:
    """Summaries an automation would have written for long imported items."""
    for key, summary in context.data["memory"].get("summaries", {}).items():
        item = await context.session.get_one(MemoryItem, context.items[key])
        await memory.set_summary(context.session, item.id, summary.strip(), of=item.content_hash)


async def add_facts(context: SampleContext) -> None:
    """Facts written by people (some verified) and extracted ones (some awaiting review)."""
    session = context.session
    for spec in context.data["memory"]["facts"]:
        origin = FactOrigin(spec.get("origin", "manual"))
        manual = origin is FactOrigin.MANUAL
        fact = await memory.create_fact(
            session,
            context.principal(spec["by"]) if manual else None,
            body=spec["body"].strip(),
            title=spec.get("title"),
            evidence_ids=[context.items[key] for key in spec["evidence"]],
            origin=origin,
            labels=spec.get("labels", ()),
        )
        context.items[spec["key"]] = fact.id
        if spec.get("verified_by"):
            await memory.set_verified(
                session, context.principal(spec["verified_by"]), fact.id, True
            )


async def trash_items(context: SampleContext) -> None:
    for spec in context.data["memory"].get("trash", []):
        await memory.trash_item(
            context.session, context.principal(spec.get("by", OWNER)), context.items[spec["key"]]
        )
