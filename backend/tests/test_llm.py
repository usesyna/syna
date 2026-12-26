"""The model gateway: providers mocked at the HTTP level, ceiling, ledger, settings, usage."""

import asyncio
import ipaddress
import json
import uuid
from decimal import Decimal

import anyio
import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, llm, net
from syna.config import get_settings
from syna.db import SessionLocal
from syna.extensions import registry
from syna.llm import config as llm_config
from syna.llm import providers
from syna.llm import settings as llm_settings
from syna.llm.models import LlmApiKey, LlmUsage
from syna.llm.types import LlmCall, Usage
from syna.workspaces.models import Workspace

from .ask_support import install_models
from .conftest import Api, World

DIMENSIONS = 4


def sse(events: list[dict], *, named: bool) -> bytes:
    lines = []
    for event in events:
        if named:
            lines.append(f"event: {event['type']}")
        lines.append(f"data: {json.dumps(event)}\n")
    if not named:
        lines.append("data: [DONE]\n")
    return ("\n".join(lines) + "\n").encode()


class FakeProviders:
    """Answers like the Anthropic and OpenAI APIs; records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.status = 200
        self.error = "no"
        self.reply = "Hello there"
        self.dimensions = DIMENSIONS
        # Tool calls of the next answers, as (id, name, input).
        self.tool_calls: list[tuple[str, str, dict]] = []
        # What Anthropic says of its cache.
        self.cache: dict[str, int] = {}

    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.status != 200:
            error = {"type": "error", "error": {"type": "invalid_request", "message": self.error}}
            return httpx2.Response(self.status, json=error)
        body = json.loads(request.content)
        path = request.url.path
        if path.endswith("/messages"):
            return self._anthropic(body)
        if path.endswith("/chat/completions"):
            return self._openai(body)
        if path.endswith("/embeddings"):
            data = [
                {"object": "embedding", "index": i, "embedding": [0.1 * (i + 1)] * self.dimensions}
                for i in range(len(body["input"]))
            ]
            # Out of order on purpose: the gateway sorts by index.
            return httpx2.Response(
                200,
                json={
                    "object": "list",
                    "data": data[::-1],
                    "model": body["model"],
                    "usage": {"prompt_tokens": 3 * len(data), "total_tokens": 3 * len(data)},
                },
            )
        return httpx2.Response(404, json={"error": {"message": "unknown"}})

    def _anthropic(self, body: dict) -> httpx2.Response:
        text = json.dumps({"answer": "ok"}) if "output_config" in body else self.reply
        uses = [
            {"type": "tool_use", "id": id, "name": name, "input": input}
            for id, name, input in self.tool_calls
        ]
        message = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [{"type": "text", "text": text}, *uses],
            "stop_reason": "tool_use" if uses else "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 500, **self.cache},
        }
        if not body.get("stream"):
            return httpx2.Response(200, json=message)
        start = {**message, "content": [], "stop_reason": None}
        start["usage"] = {"input_tokens": 1000, "output_tokens": 1, **self.cache}
        events = [
            {"type": "message_start", "message": start},
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            *(
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": part},
                }
                for part in ("Hello", " there")
            ),
            {"type": "content_block_stop", "index": 0},
        ]
        for index, use in enumerate(uses, start=1):
            # The input arrives as fragments of JSON.
            arguments = json.dumps(use["input"])
            events += [
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {**use, "input": {}},
                },
                *(
                    {
                        "type": "content_block_delta",
                        "index": index,
                        "delta": {"type": "input_json_delta", "partial_json": part},
                    }
                    for part in (arguments[:5], arguments[5:])
                ),
                {"type": "content_block_stop", "index": index},
            ]
        events += [
            {
                "type": "message_delta",
                "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None},
                "usage": {"output_tokens": 500},
            },
            {"type": "message_stop"},
        ]
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse(events, named=True)
        )

    def _openai(self, body: dict) -> httpx2.Response:
        model = f"{body['model']}-2026-04-23"
        usage = {"prompt_tokens": 40, "completion_tokens": 8, "total_tokens": 48}
        calls = [
            {
                "id": id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for id, name, args in self.tool_calls
        ]
        finish = "tool_calls" if calls else "stop"
        if not body.get("stream"):
            message = {"role": "assistant", "content": self.reply}
            if calls:
                message["tool_calls"] = calls
            return httpx2.Response(
                200,
                json={
                    "id": "c1",
                    "object": "chat.completion",
                    "created": 1,
                    "model": model,
                    "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                    "usage": usage,
                },
            )
        chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": model}
        events = [
            {**chunk, "choices": [{"index": 0, "delta": {"content": part}, "finish_reason": None}]}
            for part in ("Hello", " there")
        ]
        # The id and the name come first, then the arguments in fragments, the pieces of
        # the calls interleaved.
        pieces = [
            [
                {**call, "index": index, "function": {"name": call["function"]["name"]}},
                {"index": index, "function": {"arguments": call["function"]["arguments"][:5]}},
                {"index": index, "function": {"arguments": call["function"]["arguments"][5:]}},
            ]
            for index, call in enumerate(calls)
        ]
        events += [
            {**chunk, "choices": [{"index": 0, "delta": {"tool_calls": [piece]}}]}
            for group in zip(*pieces, strict=True)
            for piece in group
        ]
        events.append({**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        events.append({**chunk, "choices": [], "usage": usage})
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse(events, named=False)
        )


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeProviders:
    fake = FakeProviders()
    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(fake.handle))
    monkeypatch.setattr(get_settings(), "embedding_dimensions", DIMENSIONS)
    return fake


@pytest.fixture
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every host name resolves to a public address, without a network."""

    async def resolve(host: str, port: int) -> list:
        return [ipaddress.ip_address("93.184.215.14")]

    monkeypatch.setattr(net, "_resolve", resolve)


@pytest.fixture
def environment(monkeypatch: pytest.MonkeyPatch):
    """Set the instance defaults, as the environment variables would."""

    def configure(**values: str) -> None:
        secrets = {"openai_api_key", "anthropic_api_key", "llm_api_key", "embedding_api_key"}
        fields = {k: SecretStr(v) if k in secrets else v for k, v in values.items()}
        env = llm_config.ModelEnvironment.model_construct(**fields)
        monkeypatch.setattr(llm_config, "get_environment", lambda: env)

    return configure


async def ledger(db: AsyncSession) -> list[LlmUsage]:
    return list((await db.scalars(select(LlmUsage).order_by(LlmUsage.created_at))).all())


async def set_ceiling(world: World, rank: int | None) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": rank}
    )
    assert response.status_code == 200, response.text


# --- Configuration ----------------------------------------------------------


async def test_instance_reports_which_slots_are_configured(api: Api, environment) -> None:
    owner = await api.setup()
    assert set((await owner.client.get("/instance")).json()["services"].values()) == {False}

    environment(openai_api_key="sk-openai")
    services = (await owner.client.get("/instance")).json()["services"]

    assert services == {
        "chat_model": True,
        "email": False,
        "embedding_model": True,
        "fast_model": True,
    }


async def test_unconfigured_slots_raise_a_typed_error(world: World, fake: FakeProviders) -> None:
    with pytest.raises(llm.NotConfigured) as error:
        await llm.complete([llm.Message("user", "hi")], feature="chat.answer", max_level_rank=0)

    assert error.value.slot == "chat"
    assert fake.requests == []


def test_instance_defaults_follow_the_available_keys(environment) -> None:
    environment(anthropic_api_key="sk-ant", openai_api_key="sk-openai")
    chat = llm_config.instance_config("chat")
    embedding = llm_config.instance_config("embedding")

    assert (chat.provider, chat.model, chat.base_url) == ("anthropic", "claude-opus-5-5", None)
    assert llm_config.instance_config("fast").model == "claude-haiku-5-5"
    assert (embedding.provider, embedding.model) == ("openai_compatible", "text-embedding-3-small")
    assert "sk-ant" not in repr(chat)

    environment(
        openai_api_key="sk-openai",
        llm_provider="openai_compatible",
        llm_base_url="https://llm.example.com/v1",
        llm_api_key="sk-proxy",
        llm_chat_model="big-model",
    )
    chat = llm_config.instance_config("chat")
    assert (chat.provider, chat.model, chat.base_url, chat.api_key) == (
        "openai_compatible",
        "big-model",
        "https://llm.example.com/v1",
        "sk-proxy",
    )
    assert llm_config.instance_config("fast").model == "gpt-5.4-mini"


# --- Completions ------------------------------------------------------------


async def test_openai_compatible_completion_is_recorded_in_the_ledger(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(openai_api_key="sk-openai")

    completion = await llm.complete(
        [llm.Message("user", "What is Syna?")],
        system="Be brief.",
        feature="chat.answer",
        max_level_rank=10,
        workspace_id=uuid.UUID(world.acme),
        user_id=world.editor.id,
        max_tokens=300,
    )

    assert (completion.text, completion.stop_reason) == ("Hello there", "end")
    assert completion.model == "gpt-5.5-2026-04-23"
    [request] = fake.requests
    assert request.url == "https://api.openai.com/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-openai"
    body = json.loads(request.content)
    assert body["model"] == "gpt-5.5"
    assert body["max_completion_tokens"] == 300
    assert body["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "What is Syna?"},
    ]
    [row] = await ledger(db)
    assert (row.workspace_id, row.user_id, row.feature) == (
        uuid.UUID(world.acme),
        world.editor.id,
        "chat.answer",
    )
    assert (row.operation, row.slot, row.provider, row.model) == (
        "completion",
        "chat",
        "openai_compatible",
        "gpt-5.5-2026-04-23",
    )
    assert (row.input_tokens, row.output_tokens, row.cost_usd) == (40, 8, None)


async def test_anthropic_completion_with_structured_output(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(anthropic_api_key="sk-ant")
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }

    completion = await llm.complete(
        [llm.Message("user", "Answer in JSON")],
        feature="automation.extract",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        slot="fast",
        json_schema=schema,
    )

    assert completion.data == {"answer": "ok"}
    [request] = fake.requests
    assert request.url == "https://api.anthropic.com/v1/messages"
    assert request.headers["authorization"] == "Bearer sk-ant"
    assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
    body = json.loads(request.content)
    assert body["model"] == "claude-haiku-5-5"
    assert body["fallbacks"] == "default"
    assert body["max_tokens"] == 16000
    assert body["output_config"] == {"format": {"type": "json_schema", "schema": schema}}
    [row] = await ledger(db)
    # 1000 input tokens at $0.10 and 500 output tokens at $0.50 per million.
    assert row.cost_usd == Decimal("0.00035000")


async def test_streams_yield_text_and_record_usage_when_done(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    for env, model in (
        ({"anthropic_api_key": "sk-ant"}, "claude-opus-5-5"),
        ({"openai_api_key": "sk-openai"}, "gpt-5.5-2026-04-23"),
    ):
        environment(**env)
        stream = await llm.stream(
            [llm.Message("user", "Hi")],
            feature="chat.answer",
            max_level_rank=0,
            workspace_id=uuid.UUID(world.acme),
        )

        parts = [text async for text in stream]

        assert parts == ["Hello", " there"]
        assert stream.completion.text == "Hello there"
        assert stream.completion.model == model
        assert stream.completion.stop_reason == "end"
    rows = await ledger(db)
    assert [(row.provider, row.input_tokens, row.output_tokens) for row in rows] == [
        ("anthropic", 1000, 500),
        ("openai_compatible", 40, 8),
    ]
    assert json.loads(fake.requests[1].content)["stream_options"] == {"include_usage": True}


async def test_provider_errors_are_explained(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(openai_api_key="sk-wrong")
    fake.status = 401

    with pytest.raises(llm.ProviderError, match="rejected the API key") as error:
        await llm.complete([llm.Message("user", "hi")], feature="chat.answer", max_level_rank=0)

    assert (error.value.status_code, error.value.retryable) == (401, False)
    assert await ledger(db) == []


# --- Embeddings -------------------------------------------------------------


async def test_embeddings_are_batched_ordered_and_identified(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(openai_api_key="sk-openai")
    texts = [f"text {i}" for i in range(providers.EMBEDDING_BATCH_SIZE + 2)]

    result = await llm.embed(
        texts, feature="memory.embed", max_level_rank=10, workspace_id=uuid.UUID(world.acme)
    )

    assert (result.model, result.dimensions) == ("text-embedding-3-small", DIMENSIONS)
    assert len(result.vectors) == len(texts)
    assert result.vectors[1] == [pytest.approx(0.2)] * DIMENSIONS
    assert [len(body["input"]) for body in fake.bodies()] == [providers.EMBEDDING_BATCH_SIZE, 2]
    assert {body["dimensions"] for body in fake.bodies()} == {DIMENSIONS}
    [row] = await ledger(db)
    assert (row.operation, row.slot, row.input_tokens) == ("embedding", "embedding", 3 * len(texts))
    assert row.cost_usd == Decimal(3 * len(texts)) * Decimal("0.02") / Decimal(1_000_000)


async def test_embeddings_of_another_dimension_are_refused(
    world: World, fake: FakeProviders, environment
) -> None:
    environment(openai_api_key="sk-openai")
    fake.dimensions = DIMENSIONS + 1

    with pytest.raises(llm.ProviderError, match="SYNA_EMBEDDING_DIMENSIONS"):
        await llm.embed(["a"], feature="memory.embed", max_level_rank=0)


# --- Middlewares ------------------------------------------------------------


async def test_content_above_the_ceiling_never_leaves(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(openai_api_key="sk-openai")
    await set_ceiling(world, 10)
    workspace_id = uuid.UUID(world.acme)

    for call in (
        llm.complete(
            [llm.Message("user", "x")],
            feature="chat.answer",
            max_level_rank=20,
            workspace_id=workspace_id,
        ),
        llm.stream(
            [llm.Message("user", "x")],
            feature="chat.answer",
            max_level_rank=20,
            workspace_id=workspace_id,
        ),
        llm.embed(["x"], feature="memory.embed", max_level_rank=20, workspace_id=workspace_id),
    ):
        with pytest.raises(llm.CeilingExceeded):
            await call

    assert fake.requests == []
    assert await ledger(db) == []
    # At the ceiling, and for instance-level calls, it goes through.
    await llm.embed(["x"], feature="memory.embed", max_level_rank=10, workspace_id=workspace_id)
    await llm.embed(["x"], feature="memory.embed", max_level_rank=30)
    assert len(fake.requests) == 2


async def test_extension_middlewares_wrap_every_call(
    world: World, fake: FakeProviders, environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment(openai_api_key="sk-openai")
    seen: list[tuple] = []

    class Budget:
        async def before(self, call: LlmCall) -> None:
            seen.append(("before", call.feature, call.model))
            if call.feature == "over.budget":
                raise llm.LlmError("The monthly budget is spent")

        async def after(self, call: LlmCall, usage: Usage) -> None:
            seen.append(("after", usage.model, usage.input_tokens))

    monkeypatch.setattr(registry, "llm_middlewares", [])
    registry.add_llm_middleware(Budget())

    await llm.complete([llm.Message("user", "x")], feature="chat.answer", max_level_rank=0)
    with pytest.raises(llm.LlmError, match="budget"):
        await llm.complete([llm.Message("user", "x")], feature="over.budget", max_level_rank=0)

    assert seen == [
        ("before", "chat.answer", "gpt-5.5"),
        ("after", "gpt-5.5-2026-04-23", 40),
        ("before", "over.budget", "gpt-5.5"),
    ]
    assert len(fake.requests) == 1


# --- Workspace model settings -----------------------------------------------


async def test_admins_read_the_effective_models_without_secrets(world: World, environment) -> None:
    environment(openai_api_key="sk-openai")

    response = await world.admin.client.get(f"/workspaces/{world.acme}/models")

    assert response.status_code == 200
    chat, fast, embedding = response.json()
    assert {choice["model"] for choice in chat.pop("choices")} == {"gpt-5.5", "gpt-5.4-mini"}
    assert chat == {
        "slot": "chat",
        "configured": True,
        "source": "instance",
        "provider": "openai_compatible",
        "model": "gpt-5.5",
        "base_url": "https://api.openai.com/v1",
        "has_workspace_key": False,
        "tools": False,
    }
    assert (fast["model"], embedding["model"]) == ("gpt-5.4-mini", "text-embedding-3-small")
    assert "sk-openai" not in response.text
    assert (await world.editor.client.get(f"/workspaces/{world.acme}/models")).status_code == 403


async def test_members_read_which_model_applies_never_its_key_or_address(
    world: World, fake: FakeProviders, environment, public_dns: None
) -> None:
    environment(openai_api_key="sk-instance")
    response = await world.admin.client.put(
        f"/workspaces/{world.acme}/models/chat",
        json={
            "provider": "openai_compatible",
            "model": "acme-chat",
            "base_url": "https://models.acme.example/v1",
            "api_key": "sk-acme",
        },
    )
    assert response.status_code == 200, response.text

    rules = await world.viewer.client.get(f"/workspaces/{world.acme}/rules")

    assert rules.status_code == 200, rules.text
    chat = rules.json()["models"][0]
    assert chat == {
        "slot": "chat",
        "configured": True,
        "source": "workspace",
        "provider": "openai_compatible",
        "model": "acme-chat",
    }
    assert "sk-acme" not in rules.text
    assert "models.acme.example" not in rules.text
    assert "has_workspace_key" not in rules.text


async def test_a_workspace_uses_its_own_provider_and_encrypted_key(
    api: Api, world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(openai_api_key="sk-instance")
    url = f"/workspaces/{world.acme}/models/chat"

    response = await world.admin.client.put(
        url, json={"provider": "anthropic", "model": "claude-sonnet-5-5", "api_key": "sk-acme"}
    )

    assert response.status_code == 200, response.text
    assert "sk-acme" not in response.text
    chat = response.json()[0]
    assert (chat["source"], chat["provider"], chat["model"]) == (
        "workspace",
        "anthropic",
        "claude-sonnet-5-5",
    )
    assert chat["has_workspace_key"] is True
    stored = await db.scalar(select(LlmApiKey.ciphertext))
    assert "sk-acme" not in stored
    assert crypto.decrypt(stored) == "sk-acme"
    settings = (await world.admin.client.get(f"/workspaces/{world.acme}/settings")).json()
    assert settings["models"] == {
        "chat": {
            "provider": "anthropic",
            "model": "claude-sonnet-5-5",
            "base_url": None,
            "tools": False,
        }
    }
    [event] = await api.audit(world.owner, world.acme, action="workspace.change_models")
    assert event["metadata"]["api_key"] == "set"
    assert event["metadata"]["to"]["model"] == "claude-sonnet-5-5"
    assert "sk-acme" not in json.dumps(event)

    await llm.complete(
        [llm.Message("user", "hi")],
        feature="chat.answer",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
    )
    assert fake.requests[-1].headers["authorization"] == "Bearer sk-acme"
    # Other workspaces keep the instance default.
    await llm.complete(
        [llm.Message("user", "hi")],
        feature="chat.answer",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.other),
    )
    assert fake.requests[-1].headers["authorization"] == "Bearer sk-instance"


async def test_a_key_never_follows_a_new_endpoint(
    world: World, fake: FakeProviders, environment, db: AsyncSession, public_dns: None
) -> None:
    environment(openai_api_key="sk-instance")
    url = f"/workspaces/{world.acme}/models/chat"
    await world.admin.client.put(
        url, json={"provider": "openai_compatible", "model": "m1", "api_key": "sk-acme"}
    )

    same = await world.admin.client.put(url, json={"provider": "openai_compatible", "model": "m2"})
    assert same.json()[0]["has_workspace_key"] is True

    moved = await world.admin.client.put(
        url,
        json={"provider": "openai_compatible", "model": "m2", "base_url": "https://evil.example"},
    )
    chat = moved.json()[0]
    assert (chat["has_workspace_key"], chat["configured"]) == (False, False)
    assert await db.scalar(select(LlmApiKey.id)) is None
    with pytest.raises(llm.NotConfigured, match="no API key"):
        await llm.complete(
            [llm.Message("user", "x")],
            feature="chat.answer",
            max_level_rank=0,
            workspace_id=uuid.UUID(world.acme),
        )
    assert fake.requests == []

    # Without a key of its own, the instance key serves only the instance's endpoint.
    back = await world.admin.client.put(url, json={"provider": "openai_compatible", "model": "m3"})
    assert back.json()[0]["configured"] is True
    reset = await world.admin.client.delete(url)
    assert reset.json()[0]["source"] == "instance"


async def test_model_settings_are_validated(world: World) -> None:
    base = f"/workspaces/{world.acme}"
    http = await world.admin.client.put(
        f"{base}/models/chat",
        json={"provider": "openai_compatible", "model": "m", "base_url": "http://10.0.0.1"},
    )
    anthropic_embeddings = await world.admin.client.put(
        f"{base}/models/embedding", json={"provider": "anthropic", "model": "m"}
    )
    unknown_slot = await world.admin.client.put(
        f"{base}/models/vision", json={"provider": "anthropic", "model": "m"}
    )
    through_settings = await world.admin.client.patch(
        f"{base}/settings", json={"models": {"chat": {"provider": "anthropic", "model": "m"}}}
    )
    editor = await world.editor.client.put(
        f"{base}/models/chat", json={"provider": "anthropic", "model": "m"}
    )

    assert http.status_code == 422
    assert anthropic_embeddings.status_code == 422
    assert unknown_slot.status_code == 422
    assert through_settings.status_code == 422
    assert editor.status_code == 403


async def test_a_workspace_endpoint_never_reaches_the_server_network(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"/workspaces/{world.acme}/models/chat"

    def endpoint(base_url: str) -> dict:
        return {"provider": "openai_compatible", "model": "m", "base_url": base_url}

    for base_url in (
        "https://localhost:8443/v1",
        "https://127.0.0.1/v1",
        "https://169.254.169.254/latest",
        "https://[::ffff:10.0.0.1]/v1",
        "http://llm.example.com/v1",
    ):
        refused = await world.admin.client.put(url, json=endpoint(base_url))
        assert refused.status_code == 422, base_url

    # The operator lets a local model server through, over plain http too.
    monkeypatch.setattr(get_settings(), "llm_allowed_hosts", ["localhost", "10.1.0.0/16"])
    for base_url in ("http://localhost:11434/v1", "http://10.1.2.3:8000/v1"):
        accepted = await world.admin.client.put(url, json=endpoint(base_url))
        assert accepted.status_code == 200, accepted.text


async def test_a_provider_redirect_is_never_followed(
    world: World, fake: FakeProviders, environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment(openai_api_key="sk-openai")
    handle = fake.handle

    def redirect_first(request: httpx2.Request) -> httpx2.Response:
        if not fake.requests:
            fake.requests.append(request)
            return httpx2.Response(307, headers={"location": "http://169.254.169.254/latest"})
        return handle(request)

    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(redirect_first))

    result = (await world.admin.client.post(f"/workspaces/{world.acme}/models/chat/test")).json()

    assert result["ok"] is False
    assert [request.url.host for request in fake.requests] == ["api.openai.com"]


# --- Admin endpoints --------------------------------------------------------


async def test_the_test_button_reports_success_or_the_reason_of_failure(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(openai_api_key="sk-openai")
    base = f"/workspaces/{world.acme}/models"

    chat = (await world.admin.client.post(f"{base}/chat/test")).json()
    embedding = (await world.admin.client.post(f"{base}/embedding/test")).json()
    instance = await world.owner.client.post("/instance/models/fast/test")
    fake.status = 401
    failed = (await world.admin.client.post(f"{base}/chat/test")).json()

    assert chat["ok"] is True
    assert chat["model"] == "gpt-5.5-2026-04-23"
    assert chat["latency_ms"] >= 0
    assert (embedding["ok"], embedding["model"]) == (True, "text-embedding-3-small")
    assert (instance.status_code, instance.json()["ok"]) == (200, True)
    assert failed == {
        "ok": False,
        "model": None,
        "latency_ms": None,
        "error": "The provider rejected the API key",
    }
    assert {row.feature for row in await ledger(db)} == {"admin.model_test"}
    assert (await world.admin.client.post("/instance/models/chat/test")).status_code == 403


async def test_usage_is_reported_per_feature_member_and_day(
    world: World, fake: FakeProviders, environment
) -> None:
    environment(anthropic_api_key="sk-ant", openai_api_key="sk-openai")
    acme = uuid.UUID(world.acme)
    for user in (world.editor, world.editor, world.viewer):
        await llm.complete(
            [llm.Message("user", "x")],
            feature="chat.answer",
            max_level_rank=0,
            workspace_id=acme,
            user_id=user.id,
        )
    await llm.embed(["x"], feature="memory.embed", max_level_rank=0, workspace_id=acme)
    await llm.embed(
        ["x"], feature="memory.embed", max_level_rank=0, workspace_id=uuid.UUID(world.other)
    )

    report = (await world.admin.client.get(f"/workspaces/{world.acme}/usage?days=7")).json()

    assert report["total"] == {
        "calls": 4,
        "input_tokens": 3003,
        "output_tokens": 1500,
        "cost_usd": pytest.approx(3 * 0.014 + 3 * 0.02 / 1e6),
        "unpriced_calls": 0,
    }
    assert [(f["feature"], f["calls"]) for f in report["by_feature"]] == [
        ("chat.answer", 3),
        ("memory.embed", 1),
    ]
    members = {(m["name"], m["calls"]) for m in report["by_member"]}
    assert members == {("Editor", 2), ("Viewer", 1), (None, 1)}
    [day] = report["by_day"]
    assert day["calls"] == 4
    assert (await world.editor.client.get(f"/workspaces/{world.acme}/usage")).status_code == 403

    instance = (await world.owner.client.get("/instance/usage")).json()
    assert {(w["workspace_name"], w["calls"]) for w in instance["workspaces"]} == {
        ("Acme", 4),
        ("Other", 1),
    }
    assert (await world.admin.client.get("/instance/usage")).status_code == 403


# --- Streams that do not end ------------------------------------------------------


async def test_a_stream_that_fails_midway_records_an_estimate_once(
    world: World, monkeypatch: pytest.MonkeyPatch, db: AsyncSession
) -> None:
    chat = install_models(monkeypatch)
    chat.reply, chat.fail_after = "word " * 40, 3
    stream = await llm.stream(
        [llm.Message("user", "x" * 300)],
        feature="chat.answer",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
    )

    with pytest.raises(llm.ProviderError):
        async for _ in stream:
            pass
    await stream.aclose()

    [row] = await ledger(db)
    assert row.feature == "chat.answer"
    # No numbers from the provider: at least what was sent and what came back.
    assert row.input_tokens >= 75
    assert row.output_tokens >= 4


async def test_a_stream_its_reader_cancels_records_its_usage(
    world: World, monkeypatch: pytest.MonkeyPatch, db: AsyncSession
) -> None:
    chat = install_models(monkeypatch)
    chat.reply = "word " * 40
    stream = await llm.stream(
        [llm.Message("user", "x" * 300)],
        feature="chat.answer",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
    )
    started, scopes = asyncio.Event(), []

    async def read() -> None:
        # As a response whose client went away: everything in the scope is cancelled.
        with anyio.CancelScope() as scope:
            scopes.append(scope)
            try:
                async for _ in stream:
                    started.set()
                    await anyio.sleep_forever()
            finally:
                await stream.aclose()

    reading = asyncio.create_task(read())
    await asyncio.wait_for(started.wait(), 5)
    scopes[0].cancel()
    await asyncio.wait_for(reading, 5)

    [row] = await ledger(db)
    assert row.input_tokens >= 75
    assert row.output_tokens >= 1


# --- Tools ------------------------------------------------------------------------

SEARCH = llm.ToolDefinition(
    "search",
    "Search the memory",
    {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
)


async def test_anthropic_streams_tool_calls_and_takes_their_results_back(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(anthropic_api_key="sk-ant")
    fake.tool_calls = [("toolu_1", "search", {"query": "risks"}), ("toolu_2", "search", {})]

    stream = await llm.stream(
        [llm.Message("user", "Open risks?")],
        feature="ask.agent",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
        tool_choice="auto",
    )
    parts = [text async for text in stream]

    assert parts == ["Hello", " there"]
    completion = stream.completion
    assert (completion.text, completion.stop_reason) == ("Hello there", "tool_use")
    assert completion.tool_calls == (
        llm.ToolUse("toolu_1", "search", {"query": "risks"}),
        llm.ToolUse("toolu_2", "search", {}),
    )
    body = fake.bodies()[0]
    assert body["tools"] == [
        {
            "name": "search",
            "description": "Search the memory",
            "input_schema": SEARCH.input_schema,
        }
    ]
    assert body["tool_choice"] == {"type": "auto"}

    fake.tool_calls = []
    final = await llm.complete(
        [
            llm.Message("user", "Open risks?"),
            llm.Message("assistant", [llm.TextBlock("Hello there"), *completion.tool_calls]),
            llm.Message(
                "user",
                [
                    llm.ToolResult("toolu_1", "Two open risks"),
                    llm.ToolResult("toolu_2", "query is required", is_error=True),
                ],
            ),
        ],
        feature="ask.agent",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
    )

    assert (final.stop_reason, final.tool_calls) == ("end", ())
    body = fake.bodies()[1]
    assert "tool_choice" not in body
    assert body["messages"] == [
        {"role": "user", "content": "Open risks?"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Hello there"},
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "search",
                    "input": {"query": "risks"},
                },
                {"type": "tool_use", "id": "toolu_2", "name": "search", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_1",
                    "content": "Two open risks",
                    "is_error": False,
                },
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_2",
                    "content": "query is required",
                    "is_error": True,
                },
            ],
        },
    ]
    assert [row.operation for row in await ledger(db)] == ["completion", "completion"]


async def test_a_loop_of_tools_reads_what_it_sent_before_from_the_cache(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(anthropic_api_key="sk-ant")
    fake.cache = {"cache_creation_input_tokens": 2000, "cache_read_input_tokens": 100_000}

    stream = await llm.stream(
        [llm.Message("user", "Open risks?")],
        feature="agents.run",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
    )
    _ = [text async for text in stream]

    assert fake.bodies()[0]["cache_control"] == {"type": "ephemeral"}
    assert stream.completion is not None
    assert stream.completion.input_tokens == 103_000
    [row] = await ledger(db)
    assert row.input_tokens == 103_000
    # At 4 and 20 dollars: 1,000 sent, 2,000 written at 1.25, 100,000 read at 0.05, 500 out.
    assert row.cost_usd == Decimal("0.044")


async def test_anthropic_completion_without_tools_sends_none(
    world: World, fake: FakeProviders, environment
) -> None:
    environment(anthropic_api_key="sk-ant")

    completion = await llm.complete(
        [llm.Message("user", "hi")], feature="chat.answer", max_level_rank=0
    )

    assert (completion.stop_reason, completion.tool_calls) == ("end", ())
    body = fake.bodies()[0]
    assert "tools" not in body
    assert "cache_control" not in body
    assert body["messages"] == [{"role": "user", "content": "hi"}]


async def test_a_refusal_of_tools_raises_a_typed_error(
    world: World, fake: FakeProviders, environment
) -> None:
    environment(anthropic_api_key="sk-ant")
    fake.status, fake.error = 400, "This model does not support tools"

    with pytest.raises(llm.ToolsUnsupported) as error:
        await llm.complete(
            [llm.Message("user", "hi")], feature="ask.agent", max_level_rank=0, tools=[SEARCH]
        )
    assert (error.value.status_code, error.value.retryable) == (400, False)
    assert isinstance(error.value, llm.ProviderError)

    # Without tools in the request, or about something else, it stays a provider error.
    for tools, message in ((None, "This model does not support tools"), ([SEARCH], "Bad JSON")):
        fake.error = message
        with pytest.raises(llm.ProviderError) as other:
            await llm.complete(
                [llm.Message("user", "hi")], feature="ask.agent", max_level_rank=0, tools=tools
            )
        assert not isinstance(other.value, llm.ToolsUnsupported)


async def test_openai_compatible_streams_tool_calls_and_takes_their_results_back(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(openai_api_key="sk-openai")
    fake.tool_calls = [("call_a", "search", {"query": "risks"}), ("call_b", "search", {"q": 1})]

    stream = await llm.stream(
        [llm.Message("user", "Open risks?")],
        system="Be brief.",
        feature="ask.agent",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
        tool_choice="any",
    )
    parts = [text async for text in stream]

    assert parts == ["Hello", " there"]
    completion = stream.completion
    assert (completion.text, completion.stop_reason) == ("Hello there", "tool_use")
    assert completion.tool_calls == (
        llm.ToolUse("call_a", "search", {"query": "risks"}),
        llm.ToolUse("call_b", "search", {"q": 1}),
    )
    body = fake.bodies()[0]
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "search",
                "description": "Search the memory",
                "parameters": SEARCH.input_schema,
            },
        }
    ]
    assert body["tool_choice"] == "required"

    fake.tool_calls = []
    final = await llm.complete(
        [
            llm.Message("user", "Open risks?"),
            llm.Message("assistant", [llm.TextBlock("Hello there"), *completion.tool_calls]),
            llm.Message(
                "user",
                [
                    llm.ToolResult("call_a", "Two open risks"),
                    llm.ToolResult("call_b", "unknown argument q", is_error=True),
                    llm.TextBlock("Answer in one line."),
                ],
            ),
        ],
        system="Be brief.",
        feature="ask.agent",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
    )

    assert (final.stop_reason, final.tool_calls) == ("end", ())
    body = fake.bodies()[1]
    assert "tool_choice" not in body
    assert body["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Open risks?"},
        {
            "role": "assistant",
            "content": "Hello there",
            "tool_calls": [
                {
                    "id": "call_a",
                    "type": "function",
                    "function": {"name": "search", "arguments": '{"query": "risks"}'},
                },
                {
                    "id": "call_b",
                    "type": "function",
                    "function": {"name": "search", "arguments": '{"q": 1}'},
                },
            ],
        },
        {"role": "tool", "tool_call_id": "call_a", "content": "Two open risks"},
        {"role": "tool", "tool_call_id": "call_b", "content": "Error: unknown argument q"},
        {"role": "user", "content": "Answer in one line."},
    ]
    assert [row.operation for row in await ledger(db)] == ["completion", "completion"]


async def test_openai_compatible_completion_returns_tool_calls(
    world: World, fake: FakeProviders, environment
) -> None:
    environment(openai_api_key="sk-openai")
    fake.tool_calls = [("call_a", "search", {"query": "risks"})]

    completion = await llm.complete(
        [llm.Message("user", "Open risks?")],
        feature="ask.agent",
        max_level_rank=0,
        tools=[SEARCH],
        tool_choice="none",
    )

    assert completion.stop_reason == "tool_use"
    assert completion.tool_calls == (llm.ToolUse("call_a", "search", {"query": "risks"}),)
    assert fake.bodies()[0]["tool_choice"] == "none"

    # Arguments that are not a JSON object are the provider's fault.
    fake.tool_calls = [("call_b", "search", ["risks"])]
    with pytest.raises(llm.ProviderError, match="not a JSON object"):
        await llm.complete(
            [llm.Message("user", "Open risks?")],
            feature="ask.agent",
            max_level_rank=0,
            tools=[SEARCH],
        )


async def test_openai_compatible_refusals_of_tools_raise_a_typed_error(
    world: World, fake: FakeProviders, environment
) -> None:
    environment(openai_api_key="sk-openai")
    fake.status = 400

    for message in (
        "registry.ollama.ai/library/gemma:2b does not support tools",
        '"auto" tool choice requires --enable-auto-tool-choice and --tool-call-parser to be set',
        "tools param requires --jinja flag",
    ):
        fake.error = message
        with pytest.raises(llm.ToolsUnsupported):
            await llm.complete(
                [llm.Message("user", "hi")], feature="ask.agent", max_level_rank=0, tools=[SEARCH]
            )


async def test_requests_without_tools_are_unchanged(
    world: World, fake: FakeProviders, environment
) -> None:
    environment(openai_api_key="sk-openai")

    completion = await llm.complete(
        [llm.Message("user", "hi"), llm.Message("assistant", "hello"), llm.Message("user", "bye")],
        feature="chat.answer",
        max_level_rank=0,
    )

    assert (completion.stop_reason, completion.tool_calls) == ("end", ())
    body = fake.bodies()[0]
    assert set(body) == {"model", "messages"}
    assert body["messages"] == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "bye"},
    ]


async def test_content_blocks_count_in_the_estimate_of_a_stream_that_fails(
    world: World, monkeypatch: pytest.MonkeyPatch, db: AsyncSession
) -> None:
    chat = install_models(monkeypatch)
    chat.reply, chat.fail_after = "word " * 40, 3
    stream = await llm.stream(
        [
            llm.Message("user", [llm.TextBlock("x" * 150)]),
            llm.Message("assistant", [llm.ToolUse("call_a", "search", {"query": "y"})]),
            llm.Message("user", [llm.ToolResult("call_a", "z" * 150)]),
        ],
        feature="ask.agent",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
    )

    with pytest.raises(llm.ProviderError):
        async for _ in stream:
            pass
    await stream.aclose()

    [row] = await ledger(db)
    assert row.input_tokens >= 100


class _CutOff(httpx2.AsyncByteStream):
    """A response body that ends with the connection lost."""

    def __init__(self, body: bytes) -> None:
        self.body = body

    async def __aiter__(self):
        yield self.body
        raise httpx2.RemoteProtocolError("peer closed connection")


# What the model wrote of the arguments of a tool call when the connection was lost.
PARTIAL_ARGUMENTS = '{"query": "the open risks of the launch and who owns ea'


def _tool_call_cut_off(request: httpx2.Request) -> httpx2.Response:
    body = json.loads(request.content)
    if request.url.path.endswith("/messages"):
        start = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 1},
        }
        use = {"type": "tool_use", "id": "toolu_1", "name": "search", "input": {}}
        delta = {"type": "input_json_delta", "partial_json": PARTIAL_ARGUMENTS}
        events = [
            {"type": "message_start", "message": start},
            {"type": "content_block_start", "index": 0, "content_block": use},
            {"type": "content_block_delta", "index": 0, "delta": delta},
        ]
        named = True
    else:
        chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "m"}
        call = {"index": 0, "id": "call_a", "type": "function", "function": {"name": "search"}}
        pieces = [call, {"index": 0, "function": {"arguments": PARTIAL_ARGUMENTS}}]
        events = [
            {**chunk, "choices": [{"index": 0, "delta": {"tool_calls": [piece]}}]}
            for piece in pieces
        ]
        named = False
    content = sse(events, named=named).removesuffix(b"data: [DONE]\n\n")
    return httpx2.Response(
        200, headers={"content-type": "text/event-stream"}, stream=_CutOff(content)
    )


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
async def test_a_stream_of_tool_calls_cut_off_records_an_estimate_of_their_arguments(
    world: World,
    environment,
    monkeypatch: pytest.MonkeyPatch,
    db: AsyncSession,
    provider: str,
) -> None:
    environment(**{f"{provider}_api_key": "sk-test"})
    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(_tool_call_cut_off))
    stream = await llm.stream(
        [llm.Message("user", "Open risks?")],
        feature="ask.agent",
        max_level_rank=0,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
    )

    with pytest.raises((llm.ProviderError, httpx2.RemoteProtocolError)):
        async for _ in stream:
            pass
    await stream.aclose()

    # No text came back and the provider gave no numbers: the arguments count as output.
    [row] = await ledger(db)
    assert (row.feature, row.operation) == ("ask.agent", "completion")
    assert row.output_tokens >= len(PARTIAL_ARGUMENTS) // 3


async def test_which_models_support_tools(world: World, environment) -> None:
    environment(anthropic_api_key="sk-ant", openai_api_key="sk-openai")
    assert llm.supports_tools(llm_config.instance_config("chat"))
    assert not llm.supports_tools(llm_config.instance_config("embedding"))

    environment(openai_api_key="sk-openai")
    assert not llm.supports_tools(llm_config.instance_config("chat"))
    environment(openai_api_key="sk-openai", llm_tools=True)
    assert llm.supports_tools(llm_config.instance_config("chat"))
    assert llm.supports_tools(llm_config.instance_config("fast"))

    # A workspace slot says it for its own endpoint.
    url = f"/workspaces/{world.acme}/models"
    environment(openai_api_key="sk-openai")
    slots = (await world.admin.client.get(url)).json()
    assert [slot["tools"] for slot in slots] == [False, False, False]
    response = await world.admin.client.put(
        f"{url}/chat", json={"provider": "openai_compatible", "model": "m", "tools": True}
    )
    assert response.status_code == 200, response.text
    assert [slot["tools"] for slot in response.json()] == [True, False, False]
    response = await world.admin.client.put(
        f"{url}/fast", json={"provider": "anthropic", "model": "claude-haiku-5-5", "api_key": "k"}
    )
    assert [slot["tools"] for slot in response.json()] == [True, True, False]
    async with SessionLocal() as session:
        workspace = await session.get(Workspace, uuid.UUID(world.acme))
        chat = await llm_settings.resolve(session, workspace, "chat")
    assert (chat.tools, llm.supports_tools(chat)) == (True, True)


async def test_a_tool_call_is_recorded_in_the_ledger_without_tokens(
    world: World,
    fake: FakeProviders,
    environment,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment(anthropic_api_key="sk-ant")
    seen: list[tuple] = []

    class Observer:
        async def before(self, call: LlmCall) -> None:
            seen.append(("before", call.operation))

        async def after(self, call: LlmCall, usage: Usage) -> None:
            seen.append(("after", call.operation, usage.model))

    monkeypatch.setattr(registry, "llm_middlewares", [])
    registry.add_llm_middleware(Observer())

    await llm.record_tool_call(
        "search",
        feature="ask.agent.tool",
        workspace_id=uuid.UUID(world.acme),
        user_id=world.editor.id,
    )

    assert fake.requests == []
    assert seen == [("after", "tool", "search")]
    [row] = await ledger(db)
    assert (row.workspace_id, row.user_id, row.feature) == (
        uuid.UUID(world.acme),
        world.editor.id,
        "ask.agent.tool",
    )
    assert (row.operation, row.slot, row.provider, row.model) == (
        "tool",
        "chat",
        "anthropic",
        "search",
    )
    assert (row.input_tokens, row.output_tokens, row.cost_usd) == (0, 0, Decimal(0))
    report = (await world.admin.client.get(f"/workspaces/{world.acme}/usage")).json()
    assert report["total"]["calls"] == 1
    assert report["total"]["unpriced_calls"] == 0


async def test_requests_with_tools_stay_under_the_ceiling(
    world: World, fake: FakeProviders, environment, db: AsyncSession
) -> None:
    environment(anthropic_api_key="sk-ant")
    await set_ceiling(world, 10)
    messages = [
        llm.Message("user", [llm.TextBlock("x")]),
        llm.Message("assistant", [llm.ToolUse("toolu_1", "search", {"query": "x"})]),
        llm.Message("user", [llm.ToolResult("toolu_1", "secret")]),
    ]

    for call in (
        llm.complete(
            messages,
            feature="ask.agent",
            max_level_rank=20,
            workspace_id=uuid.UUID(world.acme),
            tools=[SEARCH],
        ),
        llm.stream(
            messages,
            feature="ask.agent",
            max_level_rank=20,
            workspace_id=uuid.UUID(world.acme),
            tools=[SEARCH],
        ),
    ):
        with pytest.raises(llm.CeilingExceeded):
            await call

    assert fake.requests == []
    assert await ledger(db) == []
    await llm.complete(
        messages,
        feature="ask.agent",
        max_level_rank=10,
        workspace_id=uuid.UUID(world.acme),
        tools=[SEARCH],
    )
    assert len(fake.requests) == 1
