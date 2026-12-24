"""Instance settings: values an instance admin changes at run time.

They live in the ``instance_settings`` key/value table, one row per field of
:class:`InstanceSettings`. A module that needs a new instance default adds a
field with its default here; no migration is needed.
"""

from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna.instance.models import InstanceSetting

# The colour palettes of the interface; the frontend holds their colours.
Palette = Literal["pine", "indigo", "slate", "plum", "ochre", "brick"]

# The typeface pairs of the interface; the frontend holds the fonts.
FontPair = Literal["syna", "inter", "editorial", "system"]

# The values of ``syna.workspaces.models.RowPageLayout``.
RowLayout = Literal["stacked", "panel", "tabs"]


class InstanceSettings(BaseModel):
    # Who may create company workspaces.
    workspace_creation: Literal["everyone", "instance_admins"] = "everyone"
    # Whether external agents may connect to the MCP server at /mcp.
    mcp_enabled: bool = True
    # The colour palette of the interface, for everyone on the instance.
    palette: Palette = "pine"
    # The typeface pair of the interface, for everyone on the instance.
    font_pair: FontPair = "syna"
    # Whether Ask Syna may answer in agent mode (``syna.ask.agent``); off, it always answers
    # in answer mode.
    ask_agent_mode: bool = True
    # Where the pages of database rows show their properties, unless a workspace, a project,
    # a database or the row says otherwise.
    page_layout: RowLayout = "stacked"


async def get_value(session: AsyncSession, key: str) -> Any | None:
    return await session.scalar(select(InstanceSetting.value).where(InstanceSetting.key == key))


async def set_value(session: AsyncSession, key: str, value: Any, *, overwrite: bool = True) -> None:
    stmt = insert(InstanceSetting).values(key=key, value=value)
    if overwrite:
        stmt = stmt.on_conflict_do_update(
            index_elements=[InstanceSetting.key],
            set_={"value": stmt.excluded.value, "updated_at": func.now()},
        )
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=[InstanceSetting.key])
    await session.execute(stmt)


async def delete_value(session: AsyncSession, key: str) -> None:
    await session.execute(delete(InstanceSetting).where(InstanceSetting.key == key))


async def get_settings(session: AsyncSession) -> InstanceSettings:
    rows = await session.execute(
        select(InstanceSetting.key, InstanceSetting.value).where(
            InstanceSetting.key.in_(InstanceSettings.model_fields)
        )
    )
    return InstanceSettings(**{row.key: row.value for row in rows})


async def update_settings(session: AsyncSession, changes: dict[str, Any]) -> InstanceSettings:
    for key, value in changes.items():
        await set_value(session, key, value)
    return await get_settings(session)
