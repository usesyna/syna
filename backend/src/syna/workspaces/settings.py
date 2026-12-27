"""Workspace settings: the typed view of ``workspaces.settings``.

A module that needs a workspace setting adds a field with its default to
:class:`WorkspaceSettings`, and its validation to :func:`update_settings` when
the value must be checked against the workspace. No migration is needed.
"""

import uuid
from typing import TYPE_CHECKING, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.config import get_settings as app_settings
from syna.errors import ApiError
from syna.permissions import UNLIMITED_CLEARANCE, WorkspaceAccess
from syna.workspaces import service
from syna.workspaces.models import Action, Duty, Group, Role, Workspace

if TYPE_CHECKING:
    from syna.workspaces.switches import Stopping


class ModelOverride(BaseModel):
    """A model slot configured for this workspace instead of the instance default.

    Its API key is not part of the settings: ``syna.llm`` stores it encrypted.
    """

    provider: Literal["anthropic", "openai_compatible"]
    model: str = Field(min_length=1, max_length=128)
    base_url: str | None = Field(default=None, max_length=500)
    tools: bool = Field(
        default=False,
        description="An OpenAI-compatible model accepts tools; Anthropic models always do.",
    )


# Who may do something, wherever they already are: an admin always, unless it is ``off``.
# ``groups``: only the people of the groups chosen in ``allowed_groups``.
EditorsAtMost = Literal["off", "admins", "editors", "groups"]
Anyone = Literal["off", "admins", "editors", "everyone", "groups"]
GuestInviters = Literal["off", "admins", "managers", "groups"]


class WorkspaceSettings(BaseModel):
    external_processing_max_rank: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Highest confidentiality level that may be sent to an external model provider. "
            "Null: no ceiling."
        ),
    )
    stale_page_days: int = Field(
        default=180,
        ge=1,
        le=3650,
        description="Days without an edit or a review after which a page is listed as stale.",
    )
    require_two_step: bool = Field(
        default=False,
        description=(
            "Members reach the workspace only with two-step verification on, or signed in "
            "through single sign-on. Turning it on requires the caller to satisfy it."
        ),
    )
    time_zone: str = Field(
        default="UTC",
        max_length=64,
        description=(
            "IANA time zone of the workspace (`Europe/Rome`): scheduled rules run in it, and "
            "times an agent writes without an offset are read in it."
        ),
    )
    models: dict[Literal["chat", "fast", "embedding"], ModelOverride] = Field(
        default_factory=dict,
        description=(
            "Model slots configured for this workspace. Read-only here: they are changed "
            "through /workspaces/{workspace_id}/models, which also manages their keys."
        ),
    )
    public_links: EditorsAtMost = Field(
        default="off",
        description=(
            "Who may publish a page with a public link, the form of a database or the site of a "
            "project: nobody, admins, editors and above, or `groups`. Defaults to off in "
            "company workspaces and to editors in personal ones. Turning it off suspends what "
            "is public, unless it is kept (``existing``)."
        ),
    )
    public_links_show_workspace: bool = Field(
        default=False, description="Whether public pages show the name of the workspace."
    )
    guests: GuestInviters = Field(
        default="admins",
        description=(
            "Who may invite guests (external people who only take part in the conversations "
            "they are added to) and add them to channels: nobody, admins, admins and the "
            "managers of the channel, or `groups`, where they manage the channel."
        ),
    )
    create_projects: EditorsAtMost = Field(
        default="admins",
        description="Who may create projects, by hand, with a rule or with an application.",
    )
    export: Anyone = Field(
        default="everyone",
        description=(
            "Who may download the content of projects and databases as files. It never adds to "
            "who can: exporting a project takes administering it."
        ),
    )
    personal_sources: EditorsAtMost = Field(
        default="editors",
        description="Who may connect sources of their own, that they alone look after.",
    )
    connect_apps: Anyone = Field(
        default="everyone",
        description=(
            "Whose applications and tokens reach the workspace: Claude and the other clients, "
            "personal access tokens, other Syna servers. Those of who may not stop at once."
        ),
    )
    create_agents: EditorsAtMost = Field(
        default="admins", description="Who may create agents, that work with their own access."
    )
    agents_monthly_usd: int = Field(
        default=5,
        ge=0,
        le=1000,
        description="What all the agents of one person who does not administer the workspace "
        "may spend together in a month, in US dollars. 0: they do not work.",
    )
    allowed_groups: dict[Action, list[uuid.UUID]] = Field(
        default_factory=dict,
        description="For each choice that is `groups`, the groups whose people may. Keys: "
        "the names of those settings. Replaced as a whole for each key given.",
    )
    kept: dict[Action, list[uuid.UUID]] = Field(
        default_factory=dict,
        description=(
            "Read-only: the people who may no longer do something, and whose things of before "
            "were left going (``existing=keep``)."
        ),
    )
    notification_text: Literal["summary", "full"] = Field(
        default="summary",
        description=(
            "What e-mails and push notifications carry by default: `summary` (who and where, "
            "no text of messages or comments) or `full`. People may choose otherwise within "
            "`notification_text_limit`."
        ),
    )
    notification_text_limit: Literal["summary", "full"] = Field(
        default="full",
        description=(
            "The most e-mails and push notifications may carry, whatever people choose: "
            "`summary` guarantees that no text of the workspace leaves the server that way."
        ),
    )
    custom_emoji: Literal["everyone", "admins"] = Field(
        default="everyone",
        description="Who adds custom emoji: every member (guests never), or admins only.",
    )
    link_previews: bool = Field(
        default=True,
        description="Whether external links in messages get a preview (title and description, "
        "fetched by the server from public addresses).",
    )
    integration_link_previews: bool = Field(
        default=False,
        description=(
            "Whether links posted by bots and incoming webhooks get a preview too. Off: an "
            "integration cannot make the server fetch the addresses it chooses."
        ),
    )
    index_direct_messages: bool = Field(
        default=True,
        description=(
            "Whether direct and group conversations are mirrored into the memory, where only "
            "their participants find them. Turning it off removes what was mirrored."
        ),
    )

    calls: Literal["off", "rooms", "personal", "both", "google_meet"] = Field(
        default="off",
        description=(
            "Calls in conversations, held by the service the company already uses "
            "(``syna.messaging.calls``): off; `rooms`, a fresh random room on the server of "
            "`call_link_template`; `personal`, the meeting link each person saved; `both`, the "
            "person's own link when they saved one, a fresh room otherwise; `google_meet`, a "
            "new Google Meet meeting of the person's connected Google account, or their own "
            "link (only where the instance has Google sign-in)."
        ),
    )
    call_link_template: str | None = Field(
        default=None,
        max_length=300,
        description="An https address with `{room}` once in its path or query, such as "
        "`https://meet.jit.si/{room}`: the room name and the participants' traffic go there.",
    )
    call_link_hosts: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Hosts people's own meeting links may use (`zoom.us` also allows its "
        "subdomains). Empty: any https host.",
    )

    call_database_id: uuid.UUID | None = Field(
        default=None,
        description="The database that keeps a row for each call started in a channel that is "
        "not private (``syna.messaging.call_rows``). Null: calls are not registered.",
    )

    who_knows: bool = Field(
        default=False,
        description=(
            "Whether Ask answers `who knows about ...` with up to three people, from what the "
            "asker reads (``syna.ask.who``). Only an owner turns it on; each person can leave it."
        ),
    )

    legal_hold: bool = Field(
        default=False,
        description="Nothing of the workspace is deleted for good while it is on "
        "(``syna.workspaces.hold``): messages do not expire, the trash is not emptied.",
    )

    @field_validator("call_link_hosts")
    @classmethod
    def _lowercase_hosts(cls, value: list[str]) -> list[str]:
        return list(
            dict.fromkeys(host.strip().lower().rstrip(".") for host in value if host.strip())
        )

    @field_validator("time_zone")
    @classmethod
    def _known_time_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone") from None
        return value


class RuleModel(BaseModel):
    """Which model a slot uses in the workspace: the provider and the model, nothing else."""

    slot: Literal["chat", "fast", "embedding"]
    configured: bool
    source: Literal["workspace", "instance"] | None
    provider: Literal["anthropic", "openai_compatible"] | None
    model: str | None


class WorkspaceRules(BaseModel):
    """The settings of a workspace that apply to its members, which every member may read.

    Only what a member is bound by or chooses within: no address, key or secret, nothing
    about other people. Changing them stays with owners and admins.
    """

    require_two_step: bool
    notification_text_limit: Literal["summary", "full"]
    external_processing_max_rank: int | None
    index_direct_messages: bool
    calls: Literal["off", "rooms", "personal", "both", "google_meet"]
    custom_emoji: Literal["everyone", "admins"]
    public_links: EditorsAtMost
    guests: GuestInviters
    create_projects: EditorsAtMost
    export: Anyone
    personal_sources: EditorsAtMost
    connect_apps: Anyone
    create_agents: EditorsAtMost
    who_knows: bool
    models: list[RuleModel]


def rules_of(current: WorkspaceSettings, models: list[RuleModel]) -> WorkspaceRules:
    return WorkspaceRules(
        require_two_step=current.require_two_step,
        notification_text_limit=current.notification_text_limit,
        external_processing_max_rank=current.external_processing_max_rank,
        index_direct_messages=current.index_direct_messages,
        calls=current.calls,
        custom_emoji=current.custom_emoji,
        public_links=current.public_links,
        guests=current.guests,
        create_projects=current.create_projects,
        export=current.export,
        personal_sources=current.personal_sources,
        connect_apps=current.connect_apps,
        create_agents=current.create_agents,
        who_knows=current.who_knows,
        models=models,
    )


def get_settings(workspace: Workspace) -> WorkspaceSettings:
    defaults = {
        **{action.value: permissions.who_may(action, workspace.kind) for action in Action},
        "time_zone": app_settings().default_time_zone,
    }
    return WorkspaceSettings.model_validate({**defaults, **workspace.settings})


_PUBLIC_LINKS_ORDER = ("off", "admins", "groups", "editors")
_SWITCHES = {action.value for action in Action}
# Who has a duty may change these, and nothing else here: see :func:`ensure_may_change`.
DUTY_OF = {"require_two_step": Duty.SECURITY, "external_processing_max_rank": Duty.SECURITY}
# The others are the owners' and admins'. A field that is in neither list cannot be changed.
OF_ADMINS = _SWITCHES | {
    "who_knows",
    "agents_monthly_usd",
    "allowed_groups",
    "stale_page_days",
    "time_zone",
    "public_links_show_workspace",
    "notification_text",
    "notification_text_limit",
    "custom_emoji",
    "link_previews",
    "integration_link_previews",
    "index_direct_messages",
    "calls",
    "call_link_template",
    "call_link_hosts",
    "call_database_id",
    "legal_hold",
}
READ_ONLY = {"models", "kept"}


def ensure_may_change(
    actor: WorkspaceAccess, current: WorkspaceSettings, patch: WorkspaceSettings
) -> None:
    """Every setting belongs to a duty or to the admins alone."""
    for name in patch.model_fields_set:
        duty = DUTY_OF.get(name)
        if duty is None:
            permissions.ensure_role(actor, Role.ADMIN)
        else:
            permissions.ensure_duty(actor, duty)
        if name not in OF_ADMINS and duty is None and name not in READ_ONLY:
            raise AssertionError(f"Nobody is said to change the setting {name}")
    # Asking for the second step protects, no longer asking exposes.
    if (
        "require_two_step" in patch.model_fields_set
        and current.require_two_step
        and not patch.require_two_step
    ):
        permissions.ensure_role(actor, Role.ADMIN)


def widens(current: WorkspaceSettings, patch: WorkspaceSettings) -> bool:
    """Whether ``patch`` lets more people publish, shows more on public pages, sends more
    content or money to model providers, suggests people to each other or ends a legal hold."""
    fields = patch.model_fields_set
    if "who_knows" in fields and patch.who_knows and not current.who_knows:
        return True
    if "agents_monthly_usd" in fields and patch.agents_monthly_usd > current.agents_monthly_usd:
        return True
    if "legal_hold" in fields and current.legal_hold and not patch.legal_hold:
        return True
    # Who may do what: also what restricts it, as it is asked by a person who sees what stops.
    if "allowed_groups" in fields and patch.allowed_groups != current.allowed_groups:
        return True
    if any(
        getattr(patch, name) != getattr(current, name)
        and (name not in ("public_links", "guests") or getattr(patch, name) == "groups")
        for name in fields & _SWITCHES
    ):
        return True
    if "public_links" in fields and _PUBLIC_LINKS_ORDER.index(
        patch.public_links
    ) > _PUBLIC_LINKS_ORDER.index(current.public_links):
        return True
    if "external_processing_max_rank" in fields:
        before, after = current.external_processing_max_rank, patch.external_processing_max_rank
        if before is not None and (after is None or after > before):
            return True
    # Calls send room names and people's traffic to the service the admin chose.
    if "calls" in fields and current.calls == "off" and patch.calls != "off":
        return True
    if "call_link_template" in fields and patch.call_link_template != current.call_link_template:
        return True
    if "calls" in fields and patch.calls == "google_meet" and current.calls != "google_meet":
        return True
    if "public_links_show_workspace" in fields:
        return patch.public_links_show_workspace and not current.public_links_show_workspace
    return False


async def _ensure_groups(
    session: AsyncSession, workspace_id: uuid.UUID, allowed: dict[Action, list[uuid.UUID]]
) -> None:
    wanted = {group_id for ids in allowed.values() for group_id in ids}
    known = await session.scalars(
        select(Group.id).where(Group.workspace_id == workspace_id, Group.id.in_(wanted))
    )
    if wanted - set(known):
        raise ApiError(status.HTTP_404_NOT_FOUND, "group.not_found", "Group not found")


async def update_settings(
    session: AsyncSession,
    actor: WorkspaceAccess,
    workspace: Workspace,
    patch: WorkspaceSettings,
    *,
    keep: bool = False,
) -> WorkspaceSettings:
    """Apply the fields set in ``patch``; the others keep their value. ``keep``: what people
    made, who may no longer make it, goes on (``syna.workspaces.switches``)."""
    if "kept" in patch.model_fields_set:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "settings.kept_read_only",
            "What is kept is chosen while changing who may do something",
        )
    if "models" in patch.model_fields_set:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "settings.models_read_only",
            "Model settings are changed through /workspaces/{workspace_id}/models",
        )
    current = get_settings(workspace)
    ensure_may_change(actor, current, patch)
    if "allowed_groups" in patch.model_fields_set:
        await _ensure_groups(session, workspace.id, patch.allowed_groups)
        patch.allowed_groups = {**current.allowed_groups, **patch.allowed_groups}
    changes = {
        name: {"from": getattr(current, name), "to": value}
        for name, value in patch.model_dump(exclude_unset=True).items()
        if value != getattr(current, name)
    }
    if not changes:
        return current
    if "external_processing_max_rank" in changes:
        rank = patch.external_processing_max_rank
        if rank is not None:
            await service.ensure_level_exists(session, workspace.id, rank)
        # Raising the ceiling exposes content up to it: the usual limit applies.
        permissions.ensure_can_assign_level(actor, UNLIMITED_CLEARANCE if rank is None else rank)
    if "who_knows" in changes and patch.who_knows:
        permissions.ensure_role(actor, permissions.Role.OWNER)
    updated = current.model_copy(update={name: change["to"] for name, change in changes.items()})
    from syna.messaging import calls

    calls.check_settings(updated)
    if "calls" in changes:
        calls.check_google(updated)
    from syna.workspaces import switches

    going = await switches.going(session, workspace, changes)
    public = await switches.confirmed(session, workspace.id, going)
    workspace.settings = updated.model_dump(mode="json")
    await session.flush()
    if going:
        updated = await switches.settle(session, workspace, updated, going, public, keep=keep)
    if "time_zone" in changes:
        from syna.automations.service import reschedule

        await reschedule(session, workspace.id)
    await events.emit(
        session,
        "workspace.change_settings",
        workspace_id=workspace.id,
        target_type="workspace",
        target_id=workspace.id,
        metadata={"changes": changes},
        # What lets go of it does, whatever the settings are.
        payload={"stopped": await switches.ended(session, workspace, going, public, keep=keep)},
    )
    return updated


async def preview(
    session: AsyncSession, workspace: Workspace, patch: WorkspaceSettings
) -> "list[Stopping]":
    """What would stop if who may do what became as in ``patch``. The caller rolls back."""
    from syna.workspaces import switches

    current = get_settings(workspace)
    if "allowed_groups" in patch.model_fields_set:
        await _ensure_groups(session, workspace.id, patch.allowed_groups)
        patch.allowed_groups = {**current.allowed_groups, **patch.allowed_groups}
    changes = {
        name: {"from": getattr(current, name), "to": getattr(patch, name)}
        for name in patch.model_fields_set & (_SWITCHES | {"allowed_groups"})
        if getattr(patch, name) != getattr(current, name)
    }
    going = await switches.going(session, workspace, changes)
    public = await switches.confirmed(session, workspace.id, going)
    updated = current.model_copy(update={name: c["to"] for name, c in changes.items()})
    await switches.settle(session, workspace, updated, going, {}, keep=False)
    stopped = await switches.stopping(session, workspace.id, going)
    # Also what nobody opens now: it does not stop for good without being asked about.
    return switches.counted(stopped | await switches.stopping_public(session, workspace, public))


def indexes_more_messages(current: WorkspaceSettings, patch: WorkspaceSettings) -> bool:
    """Whether ``patch`` switches the mirror of direct conversations into the memory on."""
    return (
        "index_direct_messages" in patch.model_fields_set
        and patch.index_direct_messages
        and not current.index_direct_messages
    )
