"""Helpers of the automation tests: a deterministic chat model and shortcuts to rules and runs."""

import json
import re
import uuid
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update

from syna.automations.models import AutomationRule, AutomationRun
from syna.db import SessionLocal
from syna.llm import config as llm_config
from syna.llm import providers

from .conftest import Actor
from .search_support import run_jobs

MODEL = "claude-haiku-5-5"

Reply = str | dict | Callable[[dict], Any]


class FakeModel:
    """An OpenAI-compatible chat endpoint that answers automations deterministically.

    By default it answers every kind of request sensibly, citing the sources it
    was given; ``replies`` queues specific answers (text, JSON, or a function of
    the request body). Every request body is kept for inspection.

    The searches a living block asks for before it answers are kept apart: their
    bodies in ``search_bodies``, their answers queued in ``searches`` (none by
    default), so ``bodies`` and ``replies`` are the calls that read sources.
    """

    def __init__(self) -> None:
        self.bodies: list[dict] = []
        self.replies: list[Reply] = []
        self.search_bodies: list[dict] = []
        self.searches: list[Reply] = []
        self.status = 200

    @property
    def prompts(self) -> list[str]:
        return [body["messages"][-1]["content"] for body in self.bodies]

    @property
    def systems(self) -> list[str]:
        return [body["messages"][0]["content"] for body in self.bodies]

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.endswith("/chat/completions"):
            return httpx2.Response(404, json={"error": {"message": "unknown"}})
        body = json.loads(request.content)
        schema = body.get("response_format", {}).get("json_schema", {}).get("schema", {})
        searching = "queries" in schema.get("properties", {})
        (self.search_bodies if searching else self.bodies).append(body)
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "unavailable"}})
        if searching:
            reply = self.searches.pop(0) if self.searches else {"queries": []}
        else:
            reply = self.replies.pop(0) if self.replies else self.default
        content = reply(body) if callable(reply) else reply
        if not isinstance(content, str):
            content = json.dumps(content)
        return httpx2.Response(
            200,
            json={
                "id": "c1",
                "object": "chat.completion",
                "created": 1,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100},
            },
        )

    @staticmethod
    def source_ids(body: dict) -> list[str]:
        return re.findall(r'<source id="([^"]+)">', body["messages"][-1]["content"])

    @classmethod
    def default(cls, body: dict) -> dict:
        properties = body["response_format"]["json_schema"]["schema"]["properties"]
        ids = cls.source_ids(body)
        if "summary" in properties:
            return {"summary": "A short summary of the source."}
        if "facts" in properties:
            return {"facts": [{"statement": "The launch is on 3 May.", "evidence_ids": ids[:1]}]}
        if "labels" in properties:
            return {"labels": [properties["labels"]["items"]["enum"][0]]}
        return {"statements": [{"text": "Everything is on track.", "source_ids": ids}]}


def install_model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    """A fast model for the instance, answered by the fake; no embedding model."""
    fake = FakeModel()
    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(fake.handle))
    monkeypatch.setattr(providers, "SDK_RETRIES", 0)
    env = llm_config.ModelEnvironment.model_construct(
        llm_provider="openai_compatible", llm_api_key=SecretStr("sk-test"), llm_fast_model=MODEL
    )
    monkeypatch.setattr(llm_config, "get_environment", lambda: env)
    return fake


async def due_now(task: str | None = None) -> None:
    """Make waiting jobs (debounced, delayed) due now."""
    async with SessionLocal() as session:
        await session.execute(
            text(
                "UPDATE procrastinate_jobs SET scheduled_at = now() WHERE status = 'todo'"
                + (" AND task_name = :task" if task else "")
            ),
            {"task": task} if task else {},
        )
        await session.commit()


async def run_due() -> None:
    """Run every waiting job now, page mirrors first (the debounce of a page is longer)."""
    await due_now("pages.sync_memory")
    await run_jobs()
    await due_now()
    await run_jobs()


async def waiting_jobs(task: str = "automations.run_rule") -> list[dict]:
    async with SessionLocal() as session:
        rows = await session.execute(
            text(
                "SELECT args, queueing_lock, scheduled_at FROM procrastinate_jobs "
                "WHERE task_name = :task AND status = 'todo' ORDER BY id"
            ),
            {"task": task},
        )
        return [dict(row._mapping) for row in rows]


async def rules(actor: Actor, workspace_id: str) -> list[dict]:
    response = await actor.client.get(f"/workspaces/{workspace_id}/automation-rules")
    assert response.status_code == 200, response.text
    return response.json()


async def default_rule(actor: Actor, workspace_id: str, key: str) -> dict:
    return next(rule for rule in await rules(actor, workspace_id) if rule["default_key"] == key)


async def only_defaults(workspace_id: str, *keys: str) -> None:
    """Disable every rule of the workspace but the given default rules."""
    async with SessionLocal() as session:
        await session.execute(
            update(AutomationRule)
            .where(AutomationRule.workspace_id == uuid.UUID(workspace_id))
            .values(enabled=AutomationRule.default_key.in_(keys))
        )
        await session.commit()


async def runs_of(rule_id: str | uuid.UUID) -> list[AutomationRun]:
    async with SessionLocal() as session:
        return list(
            await session.scalars(
                select(AutomationRun)
                .where(AutomationRun.rule_id == uuid.UUID(str(rule_id)))
                .order_by(AutomationRun.created_at)
            )
        )


async def load_rule(rule_id: str | uuid.UUID) -> AutomationRule:
    async with SessionLocal() as session:
        rule = await session.get(AutomationRule, uuid.UUID(str(rule_id)))
        assert rule is not None
        return rule


async def create_rule(actor: Actor, workspace_id: str, **fields) -> dict:
    response = await actor.client.post(f"/workspaces/{workspace_id}/automation-rules", json=fields)
    assert response.status_code == 201, response.text
    return response.json()
