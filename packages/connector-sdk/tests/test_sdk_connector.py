import httpx
import pytest
from pydantic import BaseModel, ValidationError
from sdk_sample import API, NotesConnector, RenameInput, RenameOutput
from syna_connector_sdk import (
    Capability,
    CheckResult,
    Connector,
    Item,
    Manifest,
    PermissionLostError,
    Target,
    UnsupportedOperationError,
    WebhookRequest,
    action,
    open_context,
)
from syna_connector_sdk.testing import target_finds


def manifest(*capabilities: Capability) -> Manifest:
    return Manifest(
        key="demo",
        name="Demo",
        description="A demo.",
        version="1.0.0",
        capabilities=set(capabilities),
    )


class WebhookOnly(Connector):
    manifest = manifest(Capability.WEBHOOK)

    async def check(self, ctx):
        return CheckResult.success()

    async def handle_webhook(self, ctx, request):
        raise NotImplementedError


def test_declared_capability_must_be_implemented():
    with pytest.raises(TypeError, match="declares the 'pull' capability"):

        class Missing(Connector):
            manifest = manifest(Capability.PULL)

            async def check(self, ctx):
                return CheckResult.success()


def test_implemented_operation_must_be_declared():
    with pytest.raises(TypeError, match="does not declare the 'webhook' capability"):

        class Undeclared(Connector):
            manifest = manifest(Capability.PULL)

            async def check(self, ctx):
                return CheckResult.success()

            async def pull(self, ctx):
                yield

            async def handle_webhook(self, ctx, request):
                raise NotImplementedError


def test_check_is_mandatory():
    class NoCheck(Connector):
        manifest = manifest()

    with pytest.raises(TypeError, match="abstract"):
        NoCheck()


async def test_undeclared_operations_are_refused():
    connector = WebhookOnly()
    async with open_context(connector.manifest) as ctx:
        assert await connector.estimate(ctx) is None
        with pytest.raises(UnsupportedOperationError):
            connector.pull(ctx)
        with pytest.raises(UnsupportedOperationError):
            await connector.discover(ctx)
        with pytest.raises(UnsupportedOperationError):
            await connector.run_action(ctx, "anything", {})


async def test_unimplemented_webhook_is_refused():
    class PullOnly(Connector):
        manifest = manifest(Capability.PULL)

        async def check(self, ctx):
            return CheckResult.success()

        async def pull(self, ctx):
            yield

    connector = PullOnly()
    async with open_context(connector.manifest) as ctx:
        with pytest.raises(UnsupportedOperationError):
            await connector.handle_webhook(ctx, WebhookRequest(body=b"{}"))


def test_actions_are_collected_from_annotations():
    (rename,) = NotesConnector.actions()
    assert rename.name == "rename_note"
    assert rename.input_model is RenameInput
    assert rename.output_model is RenameOutput
    described = rename.describe()
    assert described["description"] == "Rename a note."
    assert described["input_schema"]["required"] == ["note_id", "title"]


def test_an_action_on_an_existing_object_names_it_from_its_input():
    class Input(BaseModel):
        note_id: str

    class Output(BaseModel):
        ok: bool

    class Targeted(NotesConnector):
        @action(description="Pin.", target=lambda input: Target(external_id=input.note_id))
        async def pin(self, ctx, input: Input) -> Output:
            return Output(ok=True)

        @action(
            description="Star.",
            target=lambda input: [Target(metadata={"slug": input.note_id}, type="note")],
        )
        async def star(self, ctx, input: Input) -> Output:
            return Output(ok=True)

    actions = {spec.name: spec for spec in Targeted.actions()}
    payload = Input(note_id="7")
    assert actions["pin"].targets(payload) == (Target(external_id="7"),)
    assert actions["star"].targets(payload) == (Target(metadata={"slug": "7"}, type="note"),)
    assert actions["rename_note"].targets(payload) == ()
    with pytest.raises(ValueError, match="external id, metadata or a title"):
        Target(type="note")


def test_target_finds_matches_the_way_syna_does():
    note = Item(external_id="7", type="note", title="Plan", metadata={"slug": "Plan-A", "rank": 2})
    assert target_finds(Target(external_id="7"), note)
    assert target_finds(Target(metadata={"slug": "plan-a", "rank": 2}, type="note"), note)
    assert target_finds(Target(title="PLAN"), note)
    assert not target_finds(Target(external_id="8"), note)
    assert not target_finds(Target(metadata={"slug": "plan-a"}, type="issue"), note)
    assert not target_finds(Target(metadata={"missing": "x"}), note)


def test_action_needs_pydantic_models():
    class Output(BaseModel):
        ok: bool

    with pytest.raises(TypeError, match="must be declared as"):

        @action(description="Broken.")
        async def broken(self, ctx, input: dict) -> Output:
            return Output(ok=True)


async def test_run_action_validates_input_and_output():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"url": f"{API}/n/7"})

    connector = NotesConnector()
    async with open_context(
        connector.manifest, secrets={"token": "t0ken-value"}, transport=httpx.MockTransport(handler)
    ) as ctx:
        output = await connector.run_action(ctx, "rename_note", {"note_id": "7", "title": "New"})
        assert output == RenameOutput(url=f"{API}/n/7")
        assert seen[0].method == "PATCH"
        with pytest.raises(ValidationError):
            await connector.run_action(ctx, "rename_note", {"note_id": "7"})
    assert len(seen) == 1


def test_check_result_from_error_keeps_message_and_fix():
    error = PermissionLostError("The token cannot read X.", fix="Grant read access.")
    assert CheckResult.from_error(error) == CheckResult(
        ok=False, message="The token cannot read X.", fix="Grant read access."
    )
