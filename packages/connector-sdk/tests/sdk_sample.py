"""A small connector against an imaginary notes API, shared by the SDK tests."""

from collections.abc import AsyncIterator

from pydantic import BaseModel, Field, SecretStr
from syna_connector_sdk import (
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    Context,
    Event,
    Item,
    ItemDelete,
    ItemType,
    ItemUpsert,
    Manifest,
    Resource,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResult,
    action,
    verify_hmac_sha256,
)

API = "https://notes.test"


class NotesConfig(BaseModel):
    notebooks: list[str] = Field(
        default_factory=list, title="Notebooks", description="Notebooks to import."
    )


class NotesSecrets(BaseModel):
    token: SecretStr = Field(title="API token", description="Created in the Notes settings.")
    webhook_secret: SecretStr | None = Field(
        default=None, title="Webhook secret", description="Signs the events sent by Notes."
    )


class RenameInput(BaseModel):
    note_id: str
    title: str


class RenameOutput(BaseModel):
    url: str


type NotesContext = Context[NotesConfig, NotesSecrets]


def note_item(note: dict) -> Item:
    return Item(
        external_id=f"note-{note['id']}",
        type=ItemType.DOCUMENT,
        title=note["title"],
        body=note.get("body", ""),
    )


class NotesConnector(Connector[NotesConfig, NotesSecrets]):
    manifest = Manifest(
        key="notes",
        name="Notes",
        description="Imports notes from the Notes service.",
        version="1.0.0",
        config_model=NotesConfig,
        secrets_model=NotesSecrets,
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
        discovery_field="notebooks",
    )

    def _headers(self, ctx: NotesContext) -> dict[str, str]:
        return {"Authorization": f"Bearer {ctx.secrets.token.get_secret_value()}"}

    async def check(self, ctx: NotesContext) -> CheckResult:
        await ctx.request("GET", f"{API}/me", headers=self._headers(ctx))
        return CheckResult.success()

    async def discover(self, ctx: NotesContext) -> list[Resource]:
        response = await ctx.request("GET", f"{API}/notebooks", headers=self._headers(ctx))
        return [Resource(id=book["id"], name=book["name"]) for book in response.json()]

    async def pull(self, ctx: NotesContext) -> AsyncIterator[Event]:
        params = {"after": ctx.cursor.get("after", 0)}
        pages = ctx.paginate(f"{API}/notes", params=params, headers=self._headers(ctx))
        async for response in pages:
            notes = response.json()
            for note in notes:
                if note.get("deleted"):
                    yield ItemDelete(f"note-{note['id']}")
                else:
                    yield ItemUpsert(note_item(note))
            if notes:
                yield Checkpoint({"after": notes[-1]["id"]})

    async def handle_webhook(self, ctx: NotesContext, request: WebhookRequest) -> WebhookResult:
        secret = ctx.secrets.webhook_secret
        signature = request.header("X-Notes-Signature")
        if secret is None or not verify_hmac_sha256(
            secret.get_secret_value(), request.body, signature
        ):
            raise WebhookRejectedError("The signature does not match.")
        return WebhookResult(
            events=[ItemUpsert(note_item(request.json()))],
            delivery_id=request.header("X-Notes-Delivery"),
        )

    @action(description="Rename a note.")
    async def rename_note(self, ctx: NotesContext, input: RenameInput) -> RenameOutput:
        response = await ctx.request(
            "PATCH",
            f"{API}/notes/{input.note_id}",
            json={"title": input.title},
            headers=self._headers(ctx),
        )
        return RenameOutput(url=response.json()["url"])
