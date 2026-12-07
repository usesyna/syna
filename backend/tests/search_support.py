"""Helpers of the search tests: a deterministic embedding provider and content builders."""

import asyncio
import hashlib
import json
import math
import re
import uuid
from collections.abc import Collection

import httpx2
import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionLocal
from syna.jobs import worker
from syna.jobs.models import JobError
from syna.llm import config as llm_config
from syna.llm import providers
from syna.memory import service
from syna.memory.content import SourceItem
from syna.search.text import fold

from .conftest import Actor

# Words the fake model considers to mean the same thing.
CONCEPTS = {
    "car": "vehicle",
    "automobile": "vehicle",
    "vehicle": "vehicle",
    "falcon": "bird",
    "raptor": "bird",
    "hawk": "bird",
    "invoice": "billing",
    "billing": "billing",
    "payment": "billing",
}


def fake_vector(text: str, dimensions: int) -> list[float]:
    vector = [0.0] * dimensions
    for word in re.findall(r"\w+", fold(text)):
        concept = CONCEPTS.get(word, word)
        vector[int(hashlib.sha256(concept.encode()).hexdigest(), 16) % dimensions] += 1.0
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        vector[0], norm = 1.0, 1.0
    return [value / norm for value in vector]


class FakeEmbeddings:
    """An OpenAI-compatible embeddings endpoint that records what it is sent.

    :meth:`hold` keeps one request open at the provider until :meth:`release`,
    so a test can change something while the request is in flight.
    """

    def __init__(self) -> None:
        self.inputs: list[str] = []
        self.models: list[str] = []
        self.hosts: list[str] = []
        self.status = 200
        self.requests = 0
        self.held = asyncio.Event()
        self._hold_at: int | None = None
        self._gate = asyncio.Event()

    def sent(self, fragment: str) -> bool:
        return any(fragment in text for text in self.inputs)

    def hold(self, at: int = 1) -> None:
        """Keep the ``at``-th next request waiting, once received, until :meth:`release`."""
        self._hold_at = self.requests + at
        self.held = asyncio.Event()
        self._gate = asyncio.Event()

    def release(self) -> None:
        self._gate.set()

    async def handle(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "unavailable"}})
        self.requests += 1
        self.inputs += body["input"]
        self.models.append(body["model"])
        self.hosts.append(request.url.host)
        if self.requests == self._hold_at:
            self.held.set()
            await self._gate.wait()
        data = [
            {"object": "embedding", "index": i, "embedding": fake_vector(text, body["dimensions"])}
            for i, text in enumerate(body["input"])
        ]
        tokens = sum(len(text.split()) for text in body["input"])
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "data": data,
                "model": body["model"],
                "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
            },
        )


def install_embeddings(monkeypatch: pytest.MonkeyPatch) -> FakeEmbeddings:
    """An instance-wide embedding model, answered by the fake provider."""
    fake = FakeEmbeddings()
    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(fake.handle))
    env = llm_config.ModelEnvironment.model_construct(embedding_api_key=SecretStr("sk-test"))
    monkeypatch.setattr(llm_config, "get_environment", lambda: env)
    return fake


async def run_jobs(*, failing: Collection[str] = ()) -> None:
    """Run the queued jobs, and the jobs they enqueue, that are due now.

    A job that fails is retried later, after this returns: it fails the test
    here instead, unless its task is named in ``failing``.
    """
    async with SessionLocal() as session:
        known = set(await session.scalars(select(JobError.id)))
    for _ in range(5):
        await worker.run(wait=False)
        async with SessionLocal() as session:
            due = await session.scalar(
                text(
                    "SELECT count(*) FROM procrastinate_jobs WHERE status = 'todo' "
                    "AND (scheduled_at IS NULL OR scheduled_at <= now())"
                )
            )
        if not due:
            break
    async with SessionLocal() as session:
        errors = (
            await session.execute(
                select(JobError.id, JobError.task_name, JobError.error).order_by(
                    JobError.created_at
                )
            )
        ).all()
    unexpected = [
        f"{row.task_name}: {row.error}"
        for row in errors
        if row.id not in known and row.task_name not in failing
    ]
    assert not unexpected, "Jobs failed:\n" + "\n".join(unexpected)


async def note(
    db: AsyncSession,
    actor: Actor,
    project_id: str,
    title: str | None,
    body: str = "",
    *,
    level_rank: int | None = None,
):
    item = await service.create_note(
        db,
        actor.principal,
        project_id=uuid.UUID(project_id),
        title=title,
        body=body,
        level_rank=level_rank,
    )
    await db.commit()
    return item


async def imported(
    db: AsyncSession,
    project_id: str,
    title: str,
    body: str = "",
    *,
    level_rank: int = 0,
    audience_id: uuid.UUID | None = None,
    connection_id: uuid.UUID | None = None,
    **fields,
):
    result = await service.upsert_source_item(
        db,
        connection_id=connection_id or uuid.uuid4(),
        project_id=uuid.UUID(project_id),
        level_rank=level_rank,
        source_type=fields.pop("source_type", "github"),
        item=SourceItem(
            external_id=fields.pop("external_id", uuid.uuid4().hex),
            title=title,
            body=body,
            **fields,
        ),
        audience_id=audience_id,
    )
    await db.commit()
    return result.item


async def search(client: AsyncClient, q: str, path: str = "/search", **params) -> dict:
    response = await client.get(path, params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()


def titles(page: dict) -> list[str]:
    return [hit["title"] for hit in page["hits"]]


def snippet_text(hit: dict) -> str:
    return "".join(part["text"] for part in hit["snippet"])
