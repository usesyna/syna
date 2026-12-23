"""Voice messages: recordings written out for the readers of the conversation."""

import httpx2
import pytest
from pydantic import SecretStr

from syna.llm import config as llm_config
from syna.llm import providers

from .ask_support import install_models
from .conftest import Api, World
from .mcp_support import connect, ok
from .messaging import create_channel, open_direct
from .search_support import run_jobs


class Listener:
    """A provider that writes out every recording as the same words."""

    def __init__(self) -> None:
        self.heard: list[bytes] = []
        self.asked: list[tuple[str, str]] = []
        self.status = 200

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        assert request.url.path.endswith("/audio/transcriptions")
        self.heard.append(request.read())
        self.asked.append((request.url.host, request.headers["authorization"]))
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "no"}})
        return httpx2.Response(200, json={"text": " Call me back "})


@pytest.fixture
def listener(monkeypatch: pytest.MonkeyPatch) -> Listener:
    install_models(monkeypatch)
    env = llm_config.get_environment().model_copy(update={"transcription_model": "write-it"})
    monkeypatch.setattr(llm_config, "get_environment", lambda: env)
    fake = Listener()
    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(fake.handle))
    return fake


async def say(actor, conversation: dict, content_type: str = "audio/webm") -> dict:
    url = f"/conversations/{conversation['id']}"
    file = await actor.client.post(
        f"{url}/attachments", files={"file": ("voice.webm", b"sound", content_type)}
    )
    assert file.status_code == 201, file.text
    sent = await actor.client.post(
        f"{url}/messages", json={"body": "", "attachment_ids": [file.json()["id"]]}
    )
    assert sent.status_code == 201, sent.text
    return sent.json()


async def heard(actor, message: dict) -> tuple[str | None, str | None]:
    [file] = (await actor.client.get(f"/messages/{message['id']}")).json()["attachments"]
    return file["transcript_state"], file["transcript"]


async def test_a_recording_is_written_out_for_its_readers(
    api: Api, world: World, listener: Listener
) -> None:
    channel = await create_channel(world.owner, world.general, "calls", level_rank=0)
    sent = await say(world.editor, channel)
    assert sent["attachments"][0]["transcript_state"] == "pending"
    await run_jobs()
    assert await heard(world.viewer, sent) == ("done", "Call me back")
    assert b"sound" in listener.heard[0]
    _, token = await api.token(world.editor, include_conversations=True)
    async with connect(token["token"]) as client:
        read = await ok(client, "read_conversation", conversation_id=channel["id"])
    assert "Call me back" in read.text
    # Any other file stays a file.
    other = await say(world.editor, channel, "text/plain")
    await run_jobs()
    assert await heard(world.viewer, other) == (None, None)
    assert len(listener.heard) == 1


async def test_a_recording_above_the_ceiling_is_sent_to_nobody(
    world: World, listener: Listener
) -> None:
    channel = await create_channel(world.owner, world.general, "calls", level_rank=20)
    direct = await open_direct(world.owner, world.acme, world.editor)
    first = await say(world.owner, direct)
    await run_jobs()
    assert await heard(world.owner, first) == ("done", "Call me back")
    limited = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 10}
    )
    assert limited.status_code == 200, limited.text
    for place in (channel, direct):
        sent = await say(world.owner, place)
        await run_jobs()
        assert await heard(world.owner, sent) == ("failed", None)
    assert len(listener.heard) == 1


async def test_a_recording_keeps_its_audio_when_it_cannot_be_written_out(
    world: World, listener: Listener
) -> None:
    channel = await create_channel(world.owner, world.general, "calls", level_rank=0)
    listener.status = 400
    sent = await say(world.editor, channel)
    await run_jobs()
    assert await heard(world.editor, sent) == ("failed", None)


async def test_nothing_is_written_out_without_a_model(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_models(monkeypatch)
    channel = await create_channel(world.owner, world.general, "calls", level_rank=0)
    assert await heard(world.editor, await say(world.editor, channel)) == (None, None)


async def test_the_openai_key_never_goes_to_another_provider(
    world: World, listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = llm_config.get_environment().model_copy(
        update={"transcription_base_url": "https://speech.example.com/v1"}
    )
    monkeypatch.setattr(llm_config, "get_environment", lambda: elsewhere)
    channel = await create_channel(world.owner, world.general, "calls", level_rank=0)
    assert await heard(world.editor, await say(world.editor, channel)) == (None, None)
    keyed = elsewhere.model_copy(update={"transcription_api_key": SecretStr("own-key")})
    monkeypatch.setattr(llm_config, "get_environment", lambda: keyed)
    sent = await say(world.editor, channel)
    await run_jobs()
    assert await heard(world.editor, sent) == ("done", "Call me back")
    assert listener.asked == [("speech.example.com", "Bearer own-key")]
