"""Tenancy of the inputs of a stored page block, mirror or derived fact."""

import uuid
from collections.abc import Collection

from sqlalchemy import Uuid, and_, column, or_, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions


def _ids(name: str, *columns: str):
    return table(name, *(column(key, Uuid) for key in columns))


item_inputs = _ids("memory_input_dependencies", "item_id", "input_id", "project_id")
block_inputs = _ids("block_input_dependencies", "page_id", "rule_id", "input_id", "project_id")


def inactive(inputs, *, own_project=None):
    """An input of no known project, or in an inactive one.

    With ``own_project``, an input in that project does not count: it is judged as if the
    project were active, to tell what a trashed project cannot reach from what it holds."""
    project = inputs.c.project_id
    elsewhere = ~permissions.active_project(project)
    if own_project is not None:
        elsewhere = and_(elsewhere, project != own_project)
    return or_(project.is_(None), elsewhere)


def active_item(item_id, *, correlate_inputs: bool = True, own_project=None):
    inputs = select(item_inputs.c.item_id).where(
        item_inputs.c.item_id == item_id, inactive(item_inputs, own_project=own_project)
    )
    # Keep the lookup tied to each candidate before the planner can expand all inputs.
    if correlate_inputs:
        inputs = inputs.offset(0)
    return ~inputs.exists()


def hidden_rules(page_id):
    return select(block_inputs.c.rule_id).where(
        block_inputs.c.page_id == page_id, inactive(block_inputs)
    )


async def input_map(
    session: AsyncSession, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    if not ids:
        return {}
    rows = await session.execute(
        select(item_inputs.c.item_id, item_inputs.c.input_id)
        .where(item_inputs.c.item_id.in_(ids))
        .union(
            select(block_inputs.c.page_id, block_inputs.c.input_id).where(
                block_inputs.c.page_id.in_(ids)
            )
        )
    )
    result = {}
    for source, dependency in rows:
        result.setdefault(source, set()).add(dependency)
    return result


async def all_inputs(session: AsyncSession, ids: Collection[uuid.UUID]) -> list[uuid.UUID]:
    """Freeze indirect inputs when generating another block."""
    dependencies = await input_map(session, ids)
    return list(
        dict.fromkeys(
            [*ids, *(item for values in dependencies.values() for item in sorted(values))]
        )
    )
