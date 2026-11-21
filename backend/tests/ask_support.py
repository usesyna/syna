"""Helpers of the Ask tests: a deterministic chat provider and the stream reader.

The fake answers like an OpenAI-compatible API and is registered through the
model gateway like any provider (instance defaults, HTTP transport). It records
every request, so a test can check what reached the provider. By default it
echoes the sources it was given, each with its citation, which is the worst
case for leaks: anything in the prompt ends up in the answer.
"""

import json
import re
from collections.abc import Callable

import httpx2
import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from syna.ask import router as ask_router
from syna.llm import config as llm_config
from syna.llm import providers

from .search_support import FakeEmbeddings

CHAT_MODEL = "chat-model"
FAST_MODEL = "fast-model"

_SOURCE = re.compile(
    r'<source-(\w+) number="(\d+)">\nTitle: (.*?)\n.*?\n\n(.*?)\n</source-\1>', re.DOTALL
)
_QUESTION = re.compile(r"<question-\w+>\n(.*?)\n</question-\w+>", re.DOTALL)


def sse(events: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(event)}\n" for event in events]
    return ("\n".join(lines) + "\n").encode()


class FakeChat:
    def __init__(self, embeddings: FakeEmbeddings) -> None:
        self.embeddings = embeddings
        self.requests: list[dict] = []
        self.title_requests: list[dict] = []
        self.title: str | None = None
        # A fixed reply, a function of the prompt, or None to echo the sources.
        self.reply: str | Callable[[str], str] | None = None
        # The standalone query of a follow-up; None: the question as it is.
        self.rewrite: str | None = None
        self.piece = 5
        # Fail the stream after this many pieces.
        self.fail_after: int | None = None
        self.status = 200

    # --- What the provider received ---------------------------------------------

    def calls(self, model: str = CHAT_MODEL) -> list[dict]:
        return [body for body in self.requests if body["model"] == model]

    def prompts(self, model: str = CHAT_MODEL) -> list[str]:
        return [
            "\n".join(message["content"] for message in body["messages"])
            for body in self.calls(model)
        ]

    def sent(self, fragment: str) -> bool:
        """Whether any text reached the provider, in a prompt or to be embedded."""
        texts = [json.dumps(body) for body in self.requests + self.title_requests]
        texts += self.embeddings.inputs
        return any(fragment in text for text in texts)

    @staticmethod
    def sources_of(prompt: str) -> list[tuple[int, str, str]]:
        return [(int(n), title, body) for _, n, title, body in _SOURCE.findall(prompt)]

    # --- Answers -------------------------------------------------------------------

    def _text(self, body: dict) -> str:
        prompt = body["messages"][-1]["content"]
        if body["model"] == FAST_MODEL:
            if self.rewrite is not None:
                return self.rewrite
            return _QUESTION.findall(prompt)[-1]
        if callable(self.reply):
            return self.reply(prompt)
        if self.reply is not None:
            return self.reply
        sources = self.sources_of(prompt)
        if not sources:
            return "[NOT_COVERED]"
        return " ".join(f"{text.strip()} [{number}]" for number, _, text in sources)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/embeddings"):
            return self.embeddings.handle(request)
        body = json.loads(request.content)
        titling = body["messages"][0]["content"].startswith("Write a short conversation title")
        (self.title_requests if titling else self.requests).append(body)
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "refused"}})
        text = (self.title or body["messages"][-1]["content"]) if titling else self._text(body)
        model = body["model"]
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
        if not body.get("stream"):
            return httpx2.Response(
                200,
                json={
                    "id": "c1",
                    "object": "chat.completion",
                    "created": 1,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": text},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": usage,
                },
            )
        chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": model}
        pieces = [text[i : i + self.piece] for i in range(0, len(text), self.piece)]
        events = []
        for index, piece in enumerate(pieces):
            if self.fail_after is not None and index == self.fail_after:
                events.append({"error": {"message": "overloaded", "type": "server_error"}})
                break
            delta = {"index": 0, "delta": {"content": piece}, "finish_reason": None}
            events.append({**chunk, "choices": [delta]})
        else:
            events.append(
                {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            )
            events.append({**chunk, "choices": [], "usage": usage})
        content = sse(events) + (b"data: [DONE]\n\n" if self.fail_after is None else b"")
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=content)


def install_models(monkeypatch: pytest.MonkeyPatch, *, chat: bool = True) -> FakeChat:
    """Instance-wide chat, fast and embedding models answered by the fakes."""
    fake = FakeChat(FakeEmbeddings())
    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(fake.handle))
    if chat:
        env = llm_config.ModelEnvironment.model_construct(
            openai_api_key=SecretStr("sk-test"),
            llm_provider="openai_compatible",
            llm_chat_model=CHAT_MODEL,
            llm_fast_model=FAST_MODEL,
        )
    else:
        env = llm_config.ModelEnvironment.model_construct(embedding_api_key=SecretStr("sk-test"))
    monkeypatch.setattr(llm_config, "get_environment", lambda: env)
    ask_router.throttle.clear()
    return fake


async def ask(client: AsyncClient, question: str, **payload) -> dict:
    response = await client.post("/ask", json={"question": question, **payload})
    assert response.status_code == 200, response.text
    return response.json()


async def ask_stream(client: AsyncClient, question: str, **payload) -> list[tuple[str, dict]]:
    response = await client.post("/ask/stream", json={"question": question, **payload})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.split("\n\n"):
        if not block.strip():
            continue
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events
