"""GitHub repository content through the hook address: owner standing and the guarded transport."""

import base64
import hashlib
import uuid
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk.testing import MockSource, webhook_request

from syna import net
from syna.config import get_settings
from syna.connections import engine
from syna.connections.models import (
    Connection,
    ConnectionState,
    DeliveryStatus,
    WebhookDelivery,
)

from .conftest import World
from .connection_fakes import items_of, load

SECRET = "hook-s3cret-value"
REPO_ID = 1296269
C1, C2 = (hashlib.sha1(label.encode()).hexdigest() for label in ("one", "two"))
README = b"# App 2"


def github_api(api: str) -> MockSource:
    """A GitHub where a push between C1 and C2 changed the README."""
    source = MockSource()
    sha = hashlib.sha1(README).hexdigest()
    source.add(
        "GET",
        f"{api}/repos/octo/app/compare/{C1}...{C2}",
        json={
            "status": "ahead",
            "files": [{"filename": "README.md", "status": "modified", "sha": sha}],
        },
    )
    source.add(
        "GET",
        f"{api}/repos/octo/app/git/blobs/{sha}",
        json={
            "sha": sha,
            "size": len(README),
            "encoding": "base64",
            "content": base64.b64encode(README).decode(),
        },
    )
    # The file cap is checked against the tree of the pushed commit.
    source.add(
        "GET",
        f"{api}/repos/octo/app/git/trees/{C2}",
        params={"recursive": 1},
        json={
            "sha": f"tree-{C2}",
            "truncated": False,
            "tree": [
                {"path": "README.md", "mode": "100644", "type": "blob", "sha": sha, "size": 7}
            ],
        },
    )
    return source


def repository() -> dict[str, Any]:
    return {
        "id": REPO_ID,
        "full_name": "octo/app",
        "description": "About octo/app",
        "html_url": "https://github.com/octo/app",
        "default_branch": "main",
        "private": False,
    }


async def deliver(client, connection: dict, event: str, payload: dict, delivery: str):
    request = webhook_request(
        {"repository": repository(), **payload},
        headers={"X-GitHub-Event": event, "X-GitHub-Delivery": delivery},
        secret=SECRET,
        signature_header="X-Hub-Signature-256",
        signature_prefix="sha256=",
    )
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    return await client.post(f"/hooks/{hook}", content=request.body, headers=request.headers)


async def personal_github(world: World, db: AsyncSession, **config: Any) -> dict:
    response = await world.editor.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "github",
            "name": "My repositories",
            "scope": "personal",
            "config": {"repositories": ["octo/app"], **config},
            "secrets": {"access_token": "github_pat_TEST1234567890", "webhook_secret": SECRET},
        },
    )
    assert response.status_code == 201, response.text
    # Activating asks GitHub for the repositories: the state is set directly instead.
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(response.json()["id"]))
        .values(state=ConnectionState.ACTIVE)
    )
    await db.commit()
    return response.json()


async def apply_pending(db: AsyncSession) -> None:
    """Apply the accepted deliveries, as the worker does."""
    pending = await engine.pending_deliveries(db, older_than=-engine.LEASE)
    await db.commit()
    for delivery_id in pending:
        await engine.apply_delivery(delivery_id)


@pytest.fixture
def guarded(monkeypatch: pytest.MonkeyPatch) -> list[MockSource]:
    """GitHub behind the connector transport: every request is checked, then answered."""
    sources: list[MockSource] = []

    def transport(allow: net.Allowlist, **_: Any):
        return sources[-1].transport

    monkeypatch.setattr(net, "guarded_transport", transport)
    return sources


async def test_push_release_and_repository_events_reach_a_personal_connection(
    world: World, db: AsyncSession, anonymous, guarded: list[MockSource]
) -> None:
    guarded.append(github_api("https://api.github.com"))
    connection = await personal_github(world, db)
    push = {"ref": "refs/heads/main", "before": C1, "after": C2, "deleted": False}
    release = {
        "action": "published",
        "release": {
            "id": 7,
            "tag_name": "v1.0.0",
            "name": "Release v1.0.0",
            "body": "Notes",
            "draft": False,
            "prerelease": False,
            "html_url": "https://github.com/octo/app/releases/tag/v1.0.0",
            "created_at": "2026-03-01T08:00:00Z",
            "published_at": "2026-03-01T09:00:00Z",
            "author": {"login": "ada", "id": 7},
        },
    }

    issue = {
        "id": 5001,
        "number": 1,
        "title": "Crash on start",
        "body": "It crashes",
        "state": "open",
        "html_url": "https://github.com/octo/app/issues/1",
        "user": {"login": "ada", "id": 7},
        "labels": [],
        "assignees": [],
        "milestone": None,
        "created_at": "2026-01-01T09:00:00Z",
        "updated_at": "2026-02-01T10:00:00Z",
    }
    comment = {
        "id": 900,
        "body": "Same here",
        "html_url": "https://github.com/octo/app/issues/1#issuecomment-900",
        "issue_url": "https://api.github.com/repos/octo/app/issues/1",
        "user": {"login": "ada", "id": 7},
        "created_at": "2026-02-01T11:00:00Z",
        "updated_at": "2026-02-01T11:00:00Z",
    }

    for event, payload, delivery in (
        ("push", push, "d-1"),
        ("release", release, "d-2"),
        ("issues", {"action": "opened", "issue": issue}, "d-5"),
        ("issue_comment", {"action": "created", "issue": issue, "comment": comment}, "d-6"),
    ):
        response = await deliver(anonymous, connection, event, payload, delivery)
        assert response.status_code == 202, response.text
        await apply_pending(db)

    stored = await items_of(db, connection["id"])
    assert len(stored) == 4
    assert {f"{REPO_ID}:file:README.md", f"{REPO_ID}:release:7"} <= set(stored)
    assert [request.url.path for request in guarded[-1].requests] == [
        f"/repos/octo/app/compare/{C1}...{C2}",
        f"/repos/octo/app/git/trees/{C2}",
        f"/repos/octo/app/git/blobs/{hashlib.sha1(README).hexdigest()}",
    ]

    deleted = await deliver(anonymous, connection, "repository", {"action": "deleted"}, "d-3")
    assert deleted.status_code == 202, deleted.text
    await apply_pending(db)
    # The three deletes of the repository take its issues, their comments, files and releases.
    items = await items_of(db, connection["id"])
    assert len(items) == 4
    assert all(item.trashed_at is not None for item in items.values())

    # An owner who can no longer add content: the address answers as for a paused connection.
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    assert (await world.owner.client.patch(member, json={"role": "viewer"})).status_code == 200
    refused = await deliver(anonymous, connection, "push", push, "d-4")
    assert (refused.status_code, refused.json()["code"]) == (404, "webhook.not_found")
    assert (await load(db, connection["id"])).state == "paused"


async def test_a_push_reaches_github_enterprise_only_where_the_operator_allows(
    world: World, db: AsyncSession, anonymous, guarded: list[MockSource], monkeypatch
) -> None:
    api = "https://10.20.0.5/api/v3"
    guarded.append(github_api(api))
    connection = await personal_github(world, db, api_url=api)
    push = {"ref": "refs/heads/main", "before": C1, "after": C2, "deleted": False}

    # Refused before it leaves: the push is acknowledged with nothing to import.
    blocked = await deliver(anonymous, connection, "push", push, "d-1")
    assert blocked.status_code == 202, blocked.text
    await apply_pending(db)
    assert guarded[-1].requests == []
    assert await items_of(db, connection["id"]) == {}

    monkeypatch.setattr(get_settings(), "connector_allowed_hosts", ["10.20.0.0/16"])
    # Another push: the same signed body again would be a replay.
    again = {**push, "pusher": {"name": "octo"}}
    allowed = await deliver(anonymous, connection, "push", again, "d-2")
    assert allowed.status_code == 202, allowed.text
    await apply_pending(db)
    assert set(await items_of(db, connection["id"])) == {f"{REPO_ID}:file:README.md"}


async def test_a_github_delivery_seen_before_is_dropped_before_github_is_asked(
    world: World, db: AsyncSession, anonymous, guarded: list[MockSource]
) -> None:
    guarded.append(github_api("https://api.github.com"))
    connection = await personal_github(world, db)
    push = {"ref": "refs/heads/main", "before": C1, "after": C2, "deleted": False}
    # Received before the replay key was kept: only its GitHub delivery id is recorded.
    db.add(
        WebhookDelivery(
            connection_id=uuid.UUID(connection["id"]),
            delivery_id="d-1",
            status=DeliveryStatus.PROCESSED,
            reach=[],
        )
    )
    await db.commit()

    redelivered = await deliver(anonymous, connection, "push", push, "d-1")
    assert redelivered.json() == {"status": "duplicate"}
    assert guarded[-1].requests == []
    # The receipt learnt what was signed: that body under another delivery id is a replay.
    renamed = await deliver(anonymous, connection, "push", push, "d-9")
    assert renamed.json() == {"status": "duplicate"}
    assert guarded[-1].requests == []

    # A new push is applied; its signed body under another delivery id is a replay.
    again = {**push, "pusher": {"name": "octo"}}
    first = await deliver(anonymous, connection, "push", again, "d-2")
    assert first.status_code == 202, first.text
    # Not applied yet: where what it carries goes is not known, so nobody reads its totals.
    reach = await db.scalar(
        select(WebhookDelivery.reach).where(
            WebhookDelivery.connection_id == uuid.UUID(connection["id"]),
            WebhookDelivery.delivery_id == "d-2",
        )
    )
    assert reach is None
    asked = len(guarded[-1].requests)
    assert asked
    replayed = await deliver(anonymous, connection, "push", again, "d-3")
    assert replayed.json() == {"status": "duplicate"}
    assert len(guarded[-1].requests) == asked
    statuses = await db.scalars(
        select(WebhookDelivery.status)
        .where(WebhookDelivery.connection_id == uuid.UUID(connection["id"]))
        .order_by(WebhookDelivery.created_at, WebhookDelivery.id)
    )
    assert list(statuses).count(DeliveryStatus.DUPLICATE) == 3


async def test_a_receipt_keyed_by_its_signed_body_alone_still_drops_a_replay(
    world: World, db: AsyncSession, anonymous, guarded: list[MockSource]
) -> None:
    guarded.append(github_api("https://api.github.com"))
    connection = await personal_github(world, db)
    push = {"ref": "refs/heads/main", "before": C1, "after": C2, "deleted": False}
    body = webhook_request({"repository": repository(), **push}, secret=SECRET).body
    # Kept while the hash of the signed body stood in for the delivery id.
    db.add(
        WebhookDelivery(
            connection_id=uuid.UUID(connection["id"]),
            delivery_id=f"sha256:{hashlib.sha256(body).hexdigest()}",
            status=DeliveryStatus.PROCESSED,
            reach=[],
        )
    )
    await db.commit()

    replayed = await deliver(anonymous, connection, "push", push, "d-7")

    assert replayed.json() == {"status": "duplicate"}
    assert guarded[-1].requests == []
