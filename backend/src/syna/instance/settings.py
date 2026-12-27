"""Instance settings: values an instance admin changes at run time.

They live in the ``instance_settings`` key/value table, one row per field of
:class:`InstanceSettings`. A module that needs a new instance default adds a
field with its default here; no migration is needed.
"""

import re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field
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


_HOST = re.compile(
    r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
)


def _host(value: str) -> str:
    """A host name as an address has it: lower case, international names in their ASCII form."""
    host = value.strip().rstrip(".").lower()
    try:
        host = host.encode("idna").decode() if not host.isascii() else host
    except UnicodeError:
        raise ValueError("Not a host name") from None
    if not _HOST.fullmatch(host):
        raise ValueError("Not a host name: write it without https:// and without a path")
    return host


Host = Annotated[str, AfterValidator(_host)]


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
    # Whether the agents of the workspaces may run (``syna.agents``); switched off, those
    # working stop at once.
    agents_enabled: bool = True
    # Where the pages of database rows show their properties, unless a workspace, a project,
    # a database or the row says otherwise.
    page_layout: RowLayout = "stacked"
    # Whether people may add other Syna servers to this one (``syna.linked``): nobody, any
    # server, or those of ``linking_hosts``.
    linking: Literal["off", "everyone", "hosts"] = "off"
    linking_hosts: list[Host] = Field(default=[], max_length=200)
    # Whether other Syna servers may ask people for access to this one.
    accept_links: bool = False
    # Whether people may use the Syna app with this server (``syna.auth.app_access``). While
    # off the devices already signed in are refused; they work again once it is back on.
    app_enabled: bool = True
    # Whether the app may keep what people opened, encrypted on their devices, to read it again
    # without a network. Once it is off the devices erase what they kept, when they next connect.
    app_offline_enabled: bool = True
    # Whether people may receive push notifications (``syna.notifications.push``). Until an
    # admin decides, they may when the configuration has the keys.
    push_enabled: bool | None = None
    # Whether that includes the Syna app, through the relay of ``SYNA_PUSH_RELAY_URL``. Off
    # until an instance admin turns it on, also where browsers have it already.
    app_push_enabled: bool = False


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
