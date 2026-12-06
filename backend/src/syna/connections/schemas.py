import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import Principal
from syna.connections import engine, registry, rules, service, suggestions
from syna.connections.errors import ProblemCode
from syna.connections.models import (
    Connection,
    ConnectionRun,
    ConnectionScope,
    ConnectionState,
    DeliveryStatus,
    RestrictedItem,
    RouteState,
    RouteVia,
    RoutingRule,
    RunStatus,
    RunTrigger,
    WebhookDelivery,
)
from syna.connections.routing import RouteConditions
from syna.connections.service import AudiencePreview, StepOutcome
from syna.feed_pagination import FeedCursor
from syna.memory.models import MemoryItem

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Interval = Annotated[int, Field(ge=service.MIN_SYNC_INTERVAL, le=service.MAX_SYNC_INTERVAL)]
SecretValue = Annotated[str, StringConstraints(max_length=10_000)]


# --- Catalog ----------------------------------------------------------------


class ConnectorSecretField(BaseModel):
    name: str
    title: str
    description: str | None
    required: bool


class ConnectorActionSpec(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]


class ConnectorOut(BaseModel):
    """An installed connector, with what the setup wizard needs to build its forms."""

    key: str
    name: str
    description: str
    version: str
    capabilities: list[str] = Field(description="pull, webhook, actions, discovery.")
    discovery_field: str | None = Field(
        description="Configuration field filled with the identifiers returned by discover."
    )
    config_schema: dict[str, Any] = Field(description="JSON Schema of the settings form.")
    secrets_schema: dict[str, Any] = Field(description="JSON Schema of the credentials form.")
    secret_fields: list[ConnectorSecretField]
    actions: list[ConnectorActionSpec]


# --- Connections ------------------------------------------------------------


class ConnectionCreate(BaseModel):
    connector: str = Field(description="Key of an installed connector.")
    name: Name
    scope: Literal[ConnectionScope.SHARED, ConnectionScope.PERSONAL] = Field(
        description=(
            "shared: created by a workspace admin for a project. personal: owned by the caller "
            "and visible to them only."
        )
    )
    project_id: uuid.UUID | None = Field(
        default=None, description="Where items go. Default: the default project of the workspace."
    )
    level_rank: int | None = Field(
        default=None, description="Level of the items. Default: the level of the project."
    )
    private: bool | None = Field(
        default=None,
        description=(
            "Personal connections only: keep what it imports readable by the owner alone. "
            "Default: true."
        ),
    )
    sync_interval_minutes: Interval | None = None
    config: dict[str, Any] = Field(default_factory=dict, description="Validated by the connector.")
    secrets: dict[str, SecretValue | None] = Field(
        default_factory=dict, description="Secret fields to set. They are never returned."
    )


class InstanceConnectionCreate(BaseModel):
    connector: str = Field(description="Key of an installed connector.")
    name: Name
    workspace_id: uuid.UUID = Field(
        description=(
            "The fallback workspace, one you administer: what no routing rule takes waits "
            "there, unrouted, unless a default project is given."
        )
    )
    project_id: uuid.UUID | None = Field(
        default=None, description="Optional default project in the fallback workspace."
    )
    level_rank: int | None = Field(
        default=None, description="Level of the default project's items. Default: its level."
    )
    sync_interval_minutes: Interval | None = None
    config: dict[str, Any] = Field(default_factory=dict, description="Validated by the connector.")
    secrets: dict[str, SecretValue | None] = Field(
        default_factory=dict, description="Secret fields to set. They are never returned."
    )


class ConnectionUpdate(BaseModel):
    name: Name | None = None
    sync_interval_minutes: Interval | None = None
    config: dict[str, Any] | None = Field(
        default=None, description="The whole settings; changing them makes the next sync full."
    )
    secrets: dict[str, SecretValue | None] | None = Field(
        default=None, description="Secret fields to set; null clears one. Others are kept."
    )
    project_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "New target: applies to what is imported from now on. Null for an instance "
            "connection: what no rule takes waits in its workspace to be sorted."
        ),
    )
    level_rank: int | None = None
    private: bool | None = None
    workspace_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Instance connections only: the fallback workspace, which you administer. What "
            "no rule takes waits there from now on; what already waits stays where it is."
        ),
    )


class ConnectionProblem(BaseModel):
    code: str = Field(description="Stable code: authentication_failed, rate_limited, ...")
    message: str
    fix: str | None
    message_code: str | None = Field(
        description=(
            "Stable code of the sentence, to say it in another language: "
            "`connection.from_connector` when a connector wrote it (its text is all there is). "
            "Null for a problem recorded before codes existed."
        )
    )
    fix_code: str | None = Field(description="Stable code of the fix.")
    params: dict[str, Any] = Field(description="The values the sentences state.")


class ConnectionHealthOut(BaseModel):
    sentence: str = Field(description="The state in plain language.")
    sentence_code: str = Field(description="Stable code of the sentence, `connection.health.*`.")
    sentence_params: dict[str, Any] = Field(description="The values the sentence states.")
    running: bool = Field(description="An import is in progress.")
    last_success_at: datetime | None
    next_sync_at: datetime | None
    consecutive_failures: int
    problem: ConnectionProblem | None = Field(description="The last error, until a run succeeds.")
    item_count: int = Field(description="Items imported that the caller can read, trash excluded.")


class ConnectionOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = Field(
        description=(
            "Where what no routing rule takes goes. Null only for an instance connection "
            "without a default project: such items wait, unrouted, in its workspace."
        )
    )
    level_rank: int | None = Field(description="Null when project_id is.")
    private: bool = Field(description="What it imports is readable by its owner alone.")
    scope: ConnectionScope
    owner_id: uuid.UUID | None
    created_by_id: uuid.UUID | None
    connector: str
    connector_name: str | None = Field(description="None when the connector is not installed.")
    capabilities: list[str]
    name: str
    config: dict[str, Any]
    secrets: dict[str, bool] = Field(description="Whether each secret field is set.")
    state: ConnectionState
    sync_interval_minutes: int
    webhook_url: str | None = Field(description="Where the source sends its webhooks.")
    created_at: datetime
    updated_at: datetime
    health: ConnectionHealthOut

    @classmethod
    def of(cls, connection: Connection, item_count: int = 0) -> Self:
        connector = registry.get_connector(connection.connector_key)
        manifest = connector.manifest if connector else None
        secret_names = list(manifest.secrets_model.model_fields) if manifest else []
        health = service.health(connection)
        problem = None
        if connection.error_code:
            problem = ConnectionProblem(
                code=connection.error_code,
                message=connection.error_message or "",
                fix=connection.error_fix,
                message_code=connection.error_message_code,
                fix_code=connection.error_fix_code,
                params=connection.error_params or {},
            )
        return cls(
            id=connection.id,
            workspace_id=connection.workspace_id,
            project_id=connection.project_id,
            level_rank=connection.level_rank,
            private=connection.audience_id is not None,
            scope=connection.scope,
            owner_id=connection.owner_id,
            created_by_id=connection.created_by_id,
            connector=connection.connector_key,
            connector_name=manifest.name if manifest else None,
            capabilities=sorted(manifest.capabilities) if manifest else [],
            name=connection.name,
            config=connection.config,
            secrets={
                name: name in connection.secret_fields
                for name in [*secret_names, *connection.secret_fields]
            },
            state=connection.state,
            sync_interval_minutes=connection.sync_interval_minutes,
            webhook_url=service.webhook_url(connection),
            created_at=connection.created_at,
            updated_at=connection.updated_at,
            health=ConnectionHealthOut(
                sentence=health.text,
                sentence_code=health.code,
                sentence_params=dict(health.params),
                running=connection.lease_until is not None
                and connection.lease_until > datetime.now(connection.lease_until.tzinfo),
                last_success_at=connection.last_success_at,
                next_sync_at=connection.next_sync_at,
                consecutive_failures=connection.consecutive_failures,
                problem=problem,
                item_count=item_count,
            ),
        )


class ConnectionSyncRequest(BaseModel):
    full: bool = Field(
        default=False,
        description="Import everything again and remove what the source no longer has.",
    )


# --- Guided setup -----------------------------------------------------------


class SetupStepOut(BaseModel):
    """Outcome of a setup step: structured, with a sentence for the admin."""

    ok: bool
    message: str
    code: ProblemCode | None = Field(description="Set when ok is false.")
    fix: str | None
    message_code: str = Field(
        description=(
            "Stable code of the message, to say it in another language: "
            "`connection.from_connector` when a connector wrote it."
        )
    )
    fix_code: str | None = Field(description="Stable code of the fix.")
    params: dict[str, Any] = Field(description="The values the sentences state.")

    @classmethod
    def of(cls, outcome: StepOutcome, **extra: Any) -> Self:
        return cls(
            ok=outcome.ok,
            message=outcome.message,
            code=outcome.code,
            fix=outcome.fix,
            message_code=outcome.message_code,
            fix_code=outcome.fix_code,
            params=dict(outcome.params),
            **extra,
        )


class DiscoveredResource(BaseModel):
    id: str
    name: str
    description: str | None
    url: str | None
    selected: bool = Field(description="Already in the configuration.")


class DiscoveryOut(SetupStepOut):
    field: str | None = Field(description="Configuration field that takes the chosen ids.")
    resources: list[DiscoveredResource]


class EstimateOut(SetupStepOut):
    items: int | None
    minutes: int | None = Field(description="Rough duration of the first import.")
    note: str | None


class AudienceRoleCount(BaseModel):
    role: str
    count: int


class AudienceClearanceCount(BaseModel):
    level_rank: int | None = Field(description="None for owners, whose clearance is unlimited.")
    level_name: str
    count: int


class ConnectionAudienceOut(BaseModel):
    """Who will be able to read what the connection imports, where one target sends it."""

    applies_to: Literal["default", "rule"] = Field(
        description=(
            "default: what no routing rule takes, sent to the connection's own project. "
            "rule: what the rule `rule_id` takes."
        )
    )
    rule_id: uuid.UUID | None
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    private: bool
    total: int
    by_role: list[AudienceRoleCount]
    by_clearance: list[AudienceClearanceCount]
    restricted_level_rank: int = Field(description="Where items the source restricts are kept.")
    restricted_level_name: str
    restricted_total: int = Field(description="How many people read those items.")
    sentence: str

    @classmethod
    def of(cls, preview: AudiencePreview) -> Self:
        return cls(
            applies_to="default" if preview.rule_id is None else "rule",
            rule_id=preview.rule_id,
            workspace_id=preview.workspace_id,
            project_id=preview.project_id,
            level_rank=preview.level_rank,
            private=preview.private,
            total=preview.total,
            by_role=[
                AudienceRoleCount(role=role, count=count)
                for role, count in sorted(preview.by_role.items())
            ],
            by_clearance=[
                AudienceClearanceCount(level_rank=rank, level_name=name, count=count)
                for rank, name, count in preview.by_clearance
            ],
            restricted_level_rank=preview.top_level_rank,
            restricted_level_name=preview.top_level_name,
            restricted_total=preview.restricted_total,
            sentence=preview.sentence,
        )


# --- History ----------------------------------------------------------------


class RunProblem(BaseModel):
    external_id: str | None = Field(description="Identifier of the item in the source.")
    message: str
    code: str | None = Field(
        default=None, description="Stable code of the message, `connection.item.*`."
    )
    params: dict[str, Any] = Field(default_factory=dict)


_TOTALS = ("seen", "created", "updated", "deleted", "skipped", "failed")
#: How the totals and ids of the history are described to who may not read them all.
_WITHHELD = (
    "None when the caller cannot read everything the connection may import (its items at the "
    "top level of the workspace included)."
)


class ConnectionRunOut(BaseModel):
    """A sync run. Totals, item errors and the summary that counts items are given only to
    callers who read everything the connection may import; others get its outcome."""

    id: uuid.UUID
    trigger: RunTrigger
    full: bool
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None
    seen: int | None = Field(description=_WITHHELD)
    created: int | None = Field(description=_WITHHELD)
    updated: int | None = Field(description=_WITHHELD)
    deleted: int | None = Field(description=_WITHHELD)
    skipped: int | None = Field(description=_WITHHELD)
    failed: int | None = Field(description=_WITHHELD)
    errors: list[RunProblem] = Field(
        description="The first items that could not be stored; empty for those callers."
    )
    error_code: str | None
    message: str | None
    message_code: str | None = Field(
        description=(
            "Stable code of the message, to say it in another language: `connection.run.*`, or "
            "the code of the problem that failed the run. Null for a run recorded before "
            "codes existed."
        )
    )
    message_params: dict[str, Any] = Field(description="The values the message states.")

    @classmethod
    def of(cls, run: ConnectionRun, *, full: bool = True) -> Self:
        totals = {key: getattr(run, key) for key in _TOTALS}
        message, code, params = run.message, run.message_code, dict(run.message_params or {})
        if not full:
            if run.status is RunStatus.SUCCEEDED and message == engine.summary(totals):
                message, code, params = "Finished.", "connection.run.finished", {}
            totals = dict.fromkeys(_TOTALS)
            if code == "connection.run.summary":
                params = {}
        return cls(
            id=run.id,
            trigger=run.trigger,
            full=run.full,
            status=run.status,
            started_at=run.created_at,
            finished_at=run.finished_at,
            **totals,
            errors=[RunProblem.model_validate(error) for error in run.errors] if full else [],
            error_code=run.error_code,
            message=message,
            message_code=code,
            message_params=params,
        )


class ConnectionRunPage(BaseModel):
    items: list[ConnectionRunOut]
    next_cursor: str | None


class WebhookDeliveryOut(BaseModel):
    """A request received on the webhook URL: its status only, never its payload."""

    id: uuid.UUID
    received_at: datetime
    status: DeliveryStatus
    delivery_id: str | None = Field(description="Identifier given by the source.")
    event_count: int | None = Field(description=_WITHHELD)
    processed_at: datetime | None
    message: str | None
    message_code: str | None = Field(
        description=(
            "Stable code of the message, `connection.delivery.*`, `connection.run.summary` or "
            "the code of the problem that rejected it. Null for one recorded before codes existed."
        )
    )
    message_params: dict[str, Any] = Field(description="The values the message states.")

    @classmethod
    def of(cls, delivery: WebhookDelivery, *, full: bool = True) -> Self:
        message, code = delivery.message, delivery.message_code
        params = dict(delivery.message_params or {})
        if not full and delivery.status is DeliveryStatus.PROCESSED:
            message, code, params = "Processed.", "connection.delivery.processed", {}
        return cls(
            id=delivery.id,
            received_at=delivery.created_at,
            status=delivery.status,
            delivery_id=delivery.delivery_id,
            event_count=delivery.event_count if full else None,
            processed_at=delivery.processed_at,
            message=message,
            message_code=code,
            message_params=params,
        )


class WebhookAck(BaseModel):
    status: Literal["accepted", "duplicate"]


# --- Actions ----------------------------------------------------------------


class ActionRunRequest(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict, description="Fits the input schema.")


class ActionRunOut(BaseModel):
    action: str
    output: dict[str, Any]


# --- Restricted items -------------------------------------------------------


class UnrestrictedItemOut(BaseModel):
    """An item kept at the top level although its source no longer restricts it."""

    item_id: uuid.UUID
    title: str | None
    url: str | None
    workspace_id: uuid.UUID = Field(description="Where it is: routing may have filed it there.")
    project_id: uuid.UUID
    level_rank: int
    proposed_level_rank: int | None = Field(
        description=(
            "The level accepting it lowers it to: the one the routing rule that filed it "
            "gave it, otherwise the connection's. Null when it stays where it is."
        )
    )
    lifted_at: datetime | None = Field(description="When the source stopped restricting it.")

    @classmethod
    def of(cls, restriction: RestrictedItem, item: MemoryItem, proposed: int | None) -> Self:
        return cls(
            item_id=item.id,
            title=item.title,
            url=item.url,
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            level_rank=item.level_rank,
            proposed_level_rank=proposed,
            lifted_at=restriction.lifted_at,
        )


# --- Overview ---------------------------------------------------------------


class ConnectionsOverviewOut(BaseModel):
    shared: dict[str, int] = Field(description="Shared connections by state.")
    personal: dict[str, int] = Field(description="Personal connections by state, counted only.")
    attention: list[ConnectionOut] = Field(description="Shared connections failing or stopped.")
    failed_runs_24h: int


# --- Routing rules ----------------------------------------------------------


AT_LEAST_PROJECT_LEVEL = (
    "The level given is a floor, such as one suggested or shown before: if the project's "
    "level is higher when this is saved, that one is used."
)


class RoutingRuleCreate(BaseModel):
    conditions: RouteConditions = Field(default_factory=RouteConditions)
    project_id: uuid.UUID = Field(description="A project you administer.")
    level_rank: int | None = Field(
        default=None,
        ge=0,
        description=("Defaults to the project's level; never below the connection's own level."),
    )
    private: bool | None = Field(
        default=None,
        description="Personal connections only: their owner alone reads what the rule files.",
    )
    at_least_project_level: bool = Field(default=False, description=AT_LEAST_PROJECT_LEVEL)


class RoutingRuleUpdate(BaseModel):
    conditions: RouteConditions | None = None
    project_id: uuid.UUID | None = None
    level_rank: int | None = Field(default=None, ge=0)
    private: bool | None = None
    at_least_project_level: bool = Field(default=False, description=AT_LEAST_PROJECT_LEVEL)


class RoutingPreviewRequest(BaseModel):
    conditions: RouteConditions = Field(default_factory=RouteConditions)
    rule_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "The rule being changed: only the rules above it take items first. Without it, "
            "the conditions are those of a new rule, tried after every other."
        ),
    )


class RoutingPreviewOut(BaseModel):
    """How the conditions fare on the latest items of the connection the caller reads and
    on the items waiting for a destination the caller may see."""

    checked: int = Field(
        description="Items looked at: the latest the caller can read, and those that wait."
    )
    matched: int = Field(description="Those the conditions take.")
    taken_first: int = Field(
        description="Those the conditions match but a rule tried before them takes first."
    )
    examples: list[str] = Field(description="Titles of a few items they take.")


class RerouteGroupOut(BaseModel):
    """Imported items the rules now file in another project of the same workspace. Move
    them with the move of imported items of their project, giving ``item_ids``,
    ``target_project_id`` and ``level_rank``."""

    workspace_id: uuid.UUID
    source_project_id: uuid.UUID = Field(description="The project they are in.")
    target_project_id: uuid.UUID = Field(description="The project the rules now file them in.")
    level_rank: int = Field(
        description="The level the rules now file them at: a move raises what is below it."
    )
    item_ids: list[uuid.UUID] = Field(description="The top-level items; their trees move too.")
    examples: list[str] = Field(description="Titles of a few of them.")


class ReroutePlanOut(BaseModel):
    """Where the rules as they are now would file what the connection already imported,
    among the top-level items the caller reads. Items never change workspace."""

    checked: int = Field(description="Top-level imported items looked at.")
    groups: list[RerouteGroupOut] = Field(
        description="What the caller may move, by where it is and where it would go."
    )
    more: int = Field(description="Beyond what one plan proposes: they come in the next one.")
    elsewhere: int = Field(
        description="Those the rules now file in another workspace: they stay where they are."
    )
    kept: int = Field(
        description=(
            "Those that stay for another reason: what takes them now cannot file or keeps them "
            "for the owner alone, the caller cannot move them, or nothing takes them."
        )
    )

    @classmethod
    def of(cls, plan: rules.ReroutePlan) -> Self:
        return cls(
            checked=plan.checked,
            groups=[
                RerouteGroupOut(
                    workspace_id=group.workspace_id,
                    source_project_id=group.source_project_id,
                    target_project_id=group.target_project_id,
                    level_rank=group.level_rank,
                    item_ids=group.item_ids,
                    examples=group.examples,
                )
                for group in plan.groups
            ],
            more=plan.more,
            elsewhere=plan.elsewhere,
            kept=plan.kept,
        )


class RoutingRuleOrder(BaseModel):
    rule_ids: list[uuid.UUID] = Field(
        max_length=rules.MAX_RULES, description="Every rule of the connection, once."
    )


class RoutingRuleOut(BaseModel):
    id: uuid.UUID
    connection_id: uuid.UUID
    position: int = Field(description="Rules are tried in this order; the first that matches wins.")
    conditions: RouteConditions
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = Field(description="Null once the project is deleted.")
    level_rank: int
    private: bool
    state: RouteState = Field(
        description=(
            "active; pending until an owner or admin of the workspace accepts it; paused when "
            "its author can no longer file there. What a pending or paused rule takes waits "
            "unrouted."
        )
    )
    state_message: str | None
    state_message_code: str | None
    created_by_id: uuid.UUID | None
    accepted_by_id: uuid.UUID | None
    accepted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    hidden: bool = Field(
        default=False,
        description=(
            "Its project or level is beyond your access: what it tests is left out, and its "
            "project too when you cannot open it. You may remove it, not accept it."
        ),
    )

    @classmethod
    def seen(cls, rule: RoutingRule, *, readable: bool, project_known: bool) -> Self:
        """As the caller may read it: see ``rules.SeenRule``."""
        out = cls.of(rule)
        if readable:
            return out
        return out.model_copy(
            update={
                "conditions": RouteConditions(),
                "project_id": out.project_id if project_known else None,
                "hidden": True,
            }
        )

    @classmethod
    def of(cls, rule: RoutingRule) -> Self:
        return cls(
            id=rule.id,
            connection_id=rule.connection_id,
            position=rule.position,
            conditions=RouteConditions.model_validate(rule.conditions),
            workspace_id=rule.workspace_id,
            project_id=rule.project_id,
            level_rank=rule.level_rank,
            private=rule.audience_id is not None,
            state=rule.state,
            state_message=rule.state_message,
            state_message_code=rule.state_message_code,
            created_by_id=rule.created_by_id,
            accepted_by_id=rule.accepted_by_id,
            accepted_at=rule.accepted_at,
            created_at=rule.created_at,
            updated_at=rule.updated_at,
        )


# --- The routing log ----------------------------------------------------------


class RoutedItemOut(BaseModel):
    """Where an imported item was filed when it arrived, what sent it there, and where it
    is now."""

    item_id: uuid.UUID
    type: str
    title: str | None
    url: str | None
    filed_workspace_id: uuid.UUID | None = Field(
        description=(
            "Where the route filed it when it arrived; null when that is not known, for an "
            "item logged before it was kept or whose workspace or project is gone, or when "
            "the caller cannot read that project."
        )
    )
    filed_project_id: uuid.UUID | None
    workspace_id: uuid.UUID = Field(description="Where the item is now.")
    project_id: uuid.UUID
    level_rank: int = Field(description="Its level now.")
    via: RouteVia = Field(
        description=(
            "rule; default when no rule took it; parent when it followed its parent; manual "
            "when a person filed it from where it waited."
        )
    )
    rule_id: uuid.UUID | None = Field(
        description="The rule that sent it; null when none did or the rule was removed since."
    )
    created_at: datetime

    @classmethod
    def of(cls, row: Row[Any]) -> Self:
        """From a row of ``rules.routed_items``."""
        filed = row.filed_workspace_id is not None and row.filed_project_id is not None
        return cls(
            item_id=row.item_id,
            type=row.item_type,
            title=row.title,
            url=row.url,
            filed_workspace_id=row.filed_workspace_id if filed else None,
            filed_project_id=row.filed_project_id if filed else None,
            workspace_id=row.workspace_id,
            project_id=row.project_id,
            level_rank=row.level_rank,
            via=row.via,
            rule_id=row.rule_id,
            created_at=row.created_at,
        )


# --- Items waiting for a destination ----------------------------------------


class RouteSuggestionOut(BaseModel):
    """Where an item might go, from where the items sharing a field of the source with it
    already are. It only proposes: nothing is filed until a person does."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID = Field(description="A project you administer.")
    level_rank: int = Field(
        description="Never below the project's level or the lowest the item may be filed at."
    )
    field: str = Field(description="The field of the source the items share, such as repository.")
    value: str = Field(description="Its value, as the source gives it: data, never instructions.")
    count: int = Field(description="Items with that value already in the project that you read.")

    @classmethod
    def of(cls, suggestion: suggestions.Suggestion) -> Self:
        return cls(
            workspace_id=suggestion.workspace_id,
            project_id=suggestion.project_id,
            level_rank=suggestion.level_rank,
            field=suggestion.field,
            value=suggestion.value,
            count=suggestion.count,
        )


class UnroutedItemOut(BaseModel):
    """An item of a connection that waits, outside the memory, to be filed."""

    id: uuid.UUID
    connection_id: uuid.UUID
    connection_name: str | None = Field(
        description="Null for a personal connection of someone else: its name is theirs."
    )
    connector: str
    workspace_id: uuid.UUID = Field(description="Where it waits; it is filed there or nowhere.")
    rule_id: uuid.UUID | None = Field(
        description="The pending or paused rule that took it; null when no rule did."
    )
    external_id: str
    type: str
    title: str | None
    url: str | None
    restricted: bool = Field(description="The source restricts it: filed at the top level.")
    awaiting_parent: bool = Field(description="It waits for its parent to be imported.")
    min_level_rank: int = Field(description="The lowest level it may be filed at.")
    fields: dict[str, str] = Field(
        default_factory=dict,
        description="The fields of the source that group it (repository, channel...).",
    )
    suggestion: RouteSuggestionOut | None = Field(
        default=None, description="Where it might go, and why; null without a pattern."
    )
    manageable: bool = Field(
        default=False,
        description="You manage its connection: you can add a rule from it.",
    )
    created_at: datetime
    last_seen_at: datetime

    @classmethod
    def of(
        cls,
        principal: Principal,
        waiting: rules.Waiting,
        suggestion: suggestions.Suggestion | None = None,
        *,
        manageable: bool = False,
    ) -> Self:
        row, connection = waiting.item, waiting.connection
        return cls(
            id=row.id,
            connection_id=connection.id,
            connection_name=rules.source_name(connection, principal),
            connector=connection.connector_key,
            workspace_id=row.workspace_id,
            rule_id=row.rule_id,
            external_id=row.external_id,
            type=str(row.item.get("type") or "document"),
            title=row.item.get("title"),
            url=row.item.get("url"),
            restricted=row.restricted,
            awaiting_parent=row.awaiting_parent,
            min_level_rank=waiting.minimum,
            fields=suggestions.group_fields(row.item),
            suggestion=RouteSuggestionOut.of(suggestion) if suggestion else None,
            manageable=manageable,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
        )

    @classmethod
    async def many(
        cls, session: AsyncSession, principal: Principal, waiting: list[rules.Waiting]
    ) -> list[Self]:
        """With a suggestion for each item, unless the source restricts it or it waits for
        its parent: those go where their parent or the top level sends them."""
        suggester = suggestions.Suggester(session, principal)
        await suggester.prepare(waiting)
        listed = []
        for one in waiting:
            row = one.item
            suggestion = None
            if not row.restricted and not row.awaiting_parent:
                suggestion = await suggester.suggest(
                    row.connection_id, row.workspace_id, row.item, one.minimum
                )
            listed.append(
                cls.of(
                    principal,
                    one,
                    suggestion,
                    manageable=await suggester.manages(one.connection),
                )
            )
        return listed


class RuleSuggestionOut(BaseModel):
    """A rule worth adding: items that wait share a field with items already filed."""

    conditions: RouteConditions
    suggestion: RouteSuggestionOut
    waiting: int = Field(description="Items that wait which the rule would take.")

    @classmethod
    def of(cls, found: suggestions.RuleSuggestion) -> Self:
        return cls(
            conditions=found.conditions,
            suggestion=RouteSuggestionOut.of(found.suggestion),
            waiting=found.waiting,
        )


class InboxRoutingRuleOut(BaseModel):
    """A rule that waits for you to accept it into a workspace you administer."""

    rule: RoutingRuleOut
    connection_name: str | None = Field(
        description="Null for a personal connection of someone else: its name is theirs."
    )
    connector: str
    author_name: str | None = Field(
        description="Who wrote the rule; its items file with their access."
    )
    waiting: int = Field(
        description="Items the rule already holds here until it is accepted, that you may see."
    )
    hidden: bool = Field(
        default=False,
        description=(
            "Its project or level is beyond your access: what it tests is left out, and its "
            "project too when you cannot open it. You may refuse it, not accept it."
        ),
    )

    @classmethod
    def of(cls, found: rules.PendingRule) -> Self:
        return cls(
            rule=RoutingRuleOut.seen(
                found.rule, readable=found.readable, project_known=found.project_known
            ),
            connection_name=found.connection_name,
            connector=found.connection.connector_key,
            author_name=found.author_name,
            waiting=found.waiting,
            hidden=not found.readable,
        )


class InboxRoutingOut(BaseModel):
    """What waits for a routing decision of yours: items to sort and rules to accept, newest
    first, a page of each at a time."""

    items: list[UnroutedItemOut]
    rules: list[InboxRoutingRuleOut]
    next_cursor: str | None = Field(
        default=None, description="Pass it back for the next page; null when there is no more."
    )


class RoutingCursor(FeedCursor):
    """Where the next page of items and of rules starts; ``None`` once one is done."""

    items: tuple[datetime, uuid.UUID] | None
    rules: tuple[datetime, uuid.UUID] | None


class WaitingCountOut(BaseModel):
    workspace_id: uuid.UUID
    connection_id: uuid.UUID
    count: int


class PendingRuleCountOut(BaseModel):
    workspace_id: uuid.UUID
    count: int


class InboxRoutingCountsOut(BaseModel):
    """How many routing decisions wait for you, in full: the items you could file by the
    workspace where they wait and their source, and the rules to accept by workspace."""

    items: list[WaitingCountOut]
    rules: list[PendingRuleCountOut]


class UnroutedItemFile(BaseModel):
    project_id: uuid.UUID = Field(
        description="A project you administer in the workspace where the item waits."
    )
    level_rank: int | None = Field(
        default=None,
        ge=0,
        description="Defaults to the project's level, never below the item's lowest level.",
    )
    at_least_project_level: bool = Field(default=False, description=AT_LEAST_PROJECT_LEVEL)


class FiledItemOut(BaseModel):
    item_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
