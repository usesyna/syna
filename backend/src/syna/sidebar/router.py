"""The caller's own sidebar layout in a workspace: read, replace, reset."""

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from syna.auth.principal import allow_guests
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.limits import SIDEBAR_LAYOUT_MAX_BYTES, SIDEBAR_LIST_MAX
from syna.permissions import WorkspaceAccess, require_workspace_role
from syna.sidebar.models import SidebarLayout
from syna.workspaces.models import Role

router = APIRouter(prefix="/workspaces/{workspace_id}/sidebar", tags=["sidebar"])

# Guests too: their sidebar is the conversations they were added to.
AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]

SectionKey = Literal["tools", "favourites", "conversations", "projects", "sources"]
# The key of a tool entry or of a group of conversations, chosen by the web app.
EntryKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]{0,59}$")]
ConversationView = Literal["threads", "saved", "scheduled"]


def _list(description: str) -> Any:
    return Field(default_factory=list, max_length=SIDEBAR_LIST_MAX, description=description)


class SidebarLayoutData(BaseModel):
    """The order and the hidden entries of a sidebar. An empty list keeps the default."""

    model_config = ConfigDict(extra="forbid")

    sections: list[SectionKey] = _list("The sections in their order.")
    tools: list[EntryKey] = _list("The tool entries in their order.")
    hidden_tools: list[EntryKey] = _list("Hidden tool entries.")
    hidden_sections: list[SectionKey] = _list("Hidden sections.")
    projects: list[uuid.UUID] = _list("Projects in their order.")
    hidden_projects: list[uuid.UUID] = _list("Hidden projects.")
    conversations: list[uuid.UUID] = _list("Conversations in their order.")
    hidden_conversations: list[uuid.UUID] = _list("Hidden conversations.")
    conversation_groups: list[EntryKey] = _list(
        "The groups inside the conversations section in their order."
    )
    conversation_views: list[ConversationView] = _list(
        "The views at the top of the conversations section in their order."
    )
    hidden_conversation_views: list[ConversationView] = _list("Hidden conversation views.")


def _stored(layout: dict[str, Any]) -> SidebarLayoutData:
    """A layout as saved; a view saved before only the known ones were accepted is dropped."""
    for name in ("conversation_views", "hidden_conversation_views"):
        if isinstance(layout.get(name), list):
            layout[name] = [view for view in layout[name] if view in get_args(ConversationView)]
    return SidebarLayoutData.model_validate(layout)


class SidebarLayoutUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layout: SidebarLayoutData


class SidebarLayoutOut(BaseModel):
    layout: SidebarLayoutData
    updated_at: datetime | None = Field(description="None while the default sidebar is in use.")


@router.get("")
async def get_sidebar_layout(access: AsMember, session: SessionDep) -> SidebarLayoutOut:
    """The caller's layout as they saved it, or an empty one."""
    found = (
        await session.execute(
            select(SidebarLayout.layout, SidebarLayout.updated_at).where(
                SidebarLayout.workspace_id == access.workspace_id,
                SidebarLayout.user_id == access.user_id,
            )
        )
    ).one_or_none()
    if found is None:
        return SidebarLayoutOut(layout=SidebarLayoutData(), updated_at=None)
    return SidebarLayoutOut(layout=_stored(dict(found.layout)), updated_at=found.updated_at)


@router.put("", responses=responses(422))
async def replace_sidebar_layout(
    payload: SidebarLayoutUpdate, access: AsMember, session: SessionDep
) -> SidebarLayoutOut:
    """Replace the caller's layout as a whole."""
    stored = payload.layout.model_dump(mode="json")
    if len(json.dumps(stored, separators=(",", ":"))) > SIDEBAR_LAYOUT_MAX_BYTES:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "sidebar.layout_too_large",
            "The sidebar layout is too large",
            params={"max_bytes": SIDEBAR_LAYOUT_MAX_BYTES},
        )
    upsert = insert(SidebarLayout).values(
        workspace_id=access.workspace_id, user_id=access.user_id, layout=stored
    )
    updated_at = await session.scalar(
        upsert.on_conflict_do_update(
            index_elements=[SidebarLayout.workspace_id, SidebarLayout.user_id],
            set_={"layout": upsert.excluded.layout, "updated_at": func.now()},
        ).returning(SidebarLayout.updated_at)
    )
    await session.commit()
    return SidebarLayoutOut(layout=payload.layout, updated_at=updated_at)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def reset_sidebar_layout(access: AsMember, session: SessionDep) -> None:
    """Back to the default sidebar."""
    await session.execute(
        delete(SidebarLayout).where(
            SidebarLayout.workspace_id == access.workspace_id,
            SidebarLayout.user_id == access.user_id,
        )
    )
    await session.commit()


allow_guests(get_sidebar_layout, replace_sidebar_layout, reset_sidebar_layout)
