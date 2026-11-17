"""A small connector driven by a scenario, and helpers to install it for a test."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import (
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    Context,
    Estimate,
    Event,
    Item,
    ItemDelete,
    ItemUpsert,
    Manifest,
    Resource,
    Target,
    UnsupportedOperationError,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResponse,
    WebhookResult,
    action,
    verify_hmac_sha256,
)

from syna.connections import registry
from syna.connections.models import Connection
from syna.memory.models import MemoryItem

TOKEN = "fake-token-0123456789"
WEBHOOK_SECRET = "fake-webhook-secret-0123"


class Crash(BaseException):
    """Stands for the worker process dying: nothing catches it."""


class FakeConfig(BaseModel):
    collections: list[str] = Field(
        default_factory=list, title="Collections", description="What to import."
    )


class FakeSecrets(BaseModel):
    token: SecretStr = Field(title="Token", description="Access token.")
    webhook_secret: SecretStr | None = Field(
        default=None, title="Webhook secret", description="Signs webhooks."
    )


class NoteInput(BaseModel):
    title: str = Field(min_length=1)


class NoteOutput(BaseModel):
    id: str


class CommentOutput(BaseModel):
    id: str
    url: str


class CommentInput(BaseModel):
    item: str = Field(description="External id of the item to comment on.")
    text: str = Field(min_length=1)


# Where the fake source keeps the comments the comment action writes.
COMMENTS_URL = "https://fake.example/comments"


def item(n: int | str, **fields) -> Item:
    return Item(
        external_id=str(n),
        type=fields.pop("type", "issue"),
        title=fields.pop("title", f"Item {n}"),
        body=fields.pop("body", f"Body {n}"),
        updated_at=fields.pop("updated_at", datetime(2026, 3, 1, tzinfo=UTC)),
        **fields,
    )


@dataclass
class Scenario:
    """What the fake source holds and how it misbehaves."""

    # Pages of a sync; the cursor is the index of the next page.
    # A string is the external id of a delete.
    pages: list[list[Item | str | ItemDelete]] = field(default_factory=list)
    # Raised when the given page starts, once.
    fail_at: dict[int, BaseException] = field(default_factory=dict)
    # Raised after the first event of the given page, once.
    crash_at: dict[int, BaseException] = field(default_factory=dict)
    check_error: Exception | None = None
    check_failure: str | None = None
    discover_error: Exception | None = None
    action_error: Exception | None = None
    # Set while a pull is under way; the pull waits for ``release`` when given.
    started: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event | None = None
    # The pull waits for the event before reading the given page, after setting ``holding``.
    hold_at: dict[int, asyncio.Event] = field(default_factory=dict)
    holding: asyncio.Event = field(default_factory=asyncio.Event)
    cursors: list[dict] = field(default_factory=list)
    actions_run: list[str] = field(default_factory=list)
    # Set when the comment action starts; it then waits for ``action_release`` when given.
    action_started: asyncio.Event = field(default_factory=asyncio.Event)
    action_release: asyncio.Event | None = None


class FakeConnector(Connector[FakeConfig, FakeSecrets]):
    manifest = Manifest(
        key="fake",
        name="Fake",
        description="A source made of lists.",
        version="1.0",
        config_model=FakeConfig,
        secrets_model=FakeSecrets,
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
        discovery_field="collections",
    )

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario

    async def check(self, ctx: Context) -> CheckResult:
        ctx.logger.info("Checking with token %s", ctx.secrets.token.get_secret_value())
        if self.scenario.check_error:
            raise self.scenario.check_error
        if self.scenario.check_failure:
            return CheckResult.failure(self.scenario.check_failure, fix="Pick another one.")
        return CheckResult.success("Connected to the fake source.")

    async def discover(self, ctx: Context) -> list[Resource]:
        if self.scenario.discover_error:
            raise self.scenario.discover_error
        return [Resource(id="a", name="Collection A"), Resource(id="b", name="Collection B")]

    async def estimate(self, ctx: Context) -> Estimate | None:
        return Estimate(items=1200, note="Comments included.")

    async def pull(self, ctx: Context) -> AsyncIterator[Event]:
        scenario = self.scenario
        scenario.cursors.append(dict(ctx.cursor))
        scenario.started.set()
        if scenario.release is not None:
            await scenario.release.wait()
        start = ctx.cursor.get("page", 0)
        for index in range(start, len(scenario.pages)):
            if index in scenario.hold_at:
                scenario.holding.set()
                await scenario.hold_at.pop(index).wait()
            if index in scenario.fail_at:
                raise scenario.fail_at.pop(index)
            for position, entry in enumerate(scenario.pages[index]):
                if isinstance(entry, ItemDelete):
                    yield entry
                else:
                    yield ItemDelete(entry) if isinstance(entry, str) else ItemUpsert(entry)
                if position == 0 and index in scenario.crash_at:
                    raise scenario.crash_at.pop(index)
            yield Checkpoint({"page": index + 1})

    async def handle_webhook(self, ctx: Context, request: WebhookRequest) -> WebhookResult:
        secret = ctx.secrets.webhook_secret
        if secret is None or not verify_hmac_sha256(
            secret.get_secret_value(), request.body, request.header("X-Fake-Signature")
        ):
            raise WebhookRejectedError("The signature does not match.")
        payload = request.json()
        return WebhookResult(
            events=[ItemUpsert(Item.model_validate(entry)) for entry in payload["items"]],
            delivery_id=request.header("X-Fake-Delivery"),
        )

    @action(description="Create a note in the source.")
    async def create_note(self, ctx: Context, input: NoteInput) -> NoteOutput:
        if self.scenario.action_error:
            raise self.scenario.action_error
        self.scenario.actions_run.append(input.title)
        return NoteOutput(id=f"note-{len(self.scenario.actions_run)}")

    @action(
        description="Comment on an item of the source.",
        target=lambda input: Target(external_id=input.item),
    )
    async def comment(self, ctx: Context, input: CommentInput) -> CommentOutput:
        self.scenario.action_started.set()
        if self.scenario.action_release is not None:
            await self.scenario.action_release.wait()
        self.scenario.actions_run.append(f"comment on {input.item}")
        number = len(self.scenario.actions_run)
        return CommentOutput(id=f"comment-{number}", url=f"{COMMENTS_URL}/{number}")


def install(monkeypatch, scenario: Scenario | None = None) -> Scenario:
    scenario = scenario or Scenario()
    monkeypatch.setitem(registry.get_registry().connectors, "fake", FakeConnector(scenario))
    return scenario


def webhook_body(*items: Item) -> bytes:
    return json.dumps({"items": [entry.model_dump(mode="json") for entry in items]}).encode()


async def items_of(db: AsyncSession, connection_id: uuid.UUID | str) -> dict[str, MemoryItem]:
    rows = await db.scalars(
        select(MemoryItem)
        .where(MemoryItem.connection_id == uuid.UUID(str(connection_id)))
        .execution_options(populate_existing=True)
    )
    return {row.external_id: row for row in rows}


async def load(db: AsyncSession, connection_id: uuid.UUID | str) -> Connection:
    connection = await db.scalar(
        select(Connection)
        .where(Connection.id == uuid.UUID(str(connection_id)))
        .execution_options(populate_existing=True)
    )
    await db.commit()
    return connection


async def expire_lease(db: AsyncSession, connection_id: uuid.UUID | str) -> None:
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(str(connection_id)))
        .values(lease_until=datetime(2000, 1, 1, tzinfo=UTC))
    )
    await db.commit()


class HooksConnector(Connector[FakeConfig, FakeSecrets]):
    """Receives webhooks the way Slack does; has nothing to pull with these settings."""

    manifest = Manifest(
        key="hooks",
        name="Hooks",
        description="Pushes only.",
        version="1.0",
        config_model=FakeConfig,
        secrets_model=FakeSecrets,
        capabilities={Capability.PULL, Capability.WEBHOOK},
    )

    def __init__(self) -> None:
        self.requests: list[WebhookRequest] = []
        self.pulls = 0

    async def check(self, ctx: Context) -> CheckResult:
        return CheckResult.success()

    async def pull(self, ctx: Context) -> AsyncIterator[Event]:
        self.pulls += 1
        raise UnsupportedOperationError("This source only pushes changes.")
        yield  # pragma: no cover

    async def handle_webhook(self, ctx: Context, request: WebhookRequest) -> WebhookResult:
        self.requests.append(request)
        if request.header("X-Hooks-Token") != ctx.secrets.token.get_secret_value():
            raise WebhookRejectedError("Unknown sender.")
        payload = request.json()
        if payload.get("type") == "url_verification":
            body = json.dumps({"challenge": payload["challenge"]})
            return WebhookResult(
                response=WebhookResponse(body=body, content_type="application/json")
            )
        return WebhookResult(
            events=[ItemUpsert(Item.model_validate(entry)) for entry in payload["items"]]
        )
