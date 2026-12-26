"""Synced blocks (``syna.synced_blocks``): a page read through MCP holds only their address,
``syna://synced-block/<id>``. Their content is read and changed here, with the access of the
token to the original page."""

from pydantic import Field

from syna.mcp.tools import Arguments, Call, Id, Names, Outcome, _audit_write, _page_line, tool
from syna.synced_blocks import service
from syna.synced_blocks.models import MAX_LINE, MAX_LINES, MAX_TITLE


class GetSyncedBlock(Arguments):
    id: Id


async def _outcome(call: Call, found: service.Found, header: str) -> Outcome:
    block, page = found.block, found.source.page
    names = await Names.load(call.session, [page.workspace_id], [page.project_id])
    text = "\n".join([block.title, *(f"- {line}" for line in block.lines)]).strip()
    return Outcome(
        {
            "synced_block": {
                "id": block.id,
                "title": block.title,
                "lines": list(block.lines),
                "version": block.version,
                "source_page_id": page.id,
                "level_rank": page.level_rank,
                "can_edit": found.can_edit,
            }
        },
        f"{header} (version {block.version}), kept by the page {_page_line(page, names)}\n\n{text}",
    )


@tool(
    "get_synced_block",
    GetSyncedBlock,
    target="synced_block",
    description=(
        "Read a synced block: a short titled list kept once and shown on several pages, where "
        "it reads [synced block](syna://synced-block/<id>). Whoever can open its original page "
        "can read it."
    ),
)
async def get_synced_block(call: Call, args: GetSyncedBlock) -> Outcome:
    found = await service.find(call.session, call.principal, args.id)
    return await _outcome(call, found, "Synced block")


class UpdateSyncedBlock(Arguments):
    id: Id
    title: str = Field(max_length=MAX_TITLE, description="Empty for a block without a title.")
    lines: list[str] = Field(
        max_length=MAX_LINES, description=f"Every line, at most {MAX_LINE} characters each."
    )
    base_version: int = Field(ge=1, description="The version you read with get_synced_block.")


@tool(
    "update_synced_block",
    UpdateSyncedBlock,
    target="synced_block",
    writes=True,
    description=(
        "Replace the title and the lines of a synced block on every page that shows it. Needs "
        "the right to edit its original page; refused when it changed since base_version."
    ),
)
async def update_synced_block(call: Call, args: UpdateSyncedBlock) -> Outcome:
    found = await service.update(
        call.session,
        call.principal,
        args.id,
        title=args.title,
        lines=args.lines,
        base_version=args.base_version,
    )
    page = found.source.page
    await _audit_write(call, workspace_id=page.workspace_id, target_type="page", target_id=page.id)
    return await _outcome(call, found, "Changed the synced block")
