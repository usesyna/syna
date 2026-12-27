"""Events: one ``emit()`` for everything worth recording or reacting to.

A service calls :func:`emit` with the session of the change it has just made.
The event goes to the audit sinks and to the in-process subscribers inside that
same transaction: it is stored if and only if the change is committed. The
caller that owns the transaction commits, also when it is about to refuse the
request (a failed sign-in is an event too).

Public API
----------
* :func:`emit`: record an event. Who did it (user, token) and from which IP
  address come from the current request; pass ``actor_user_id`` when the actor
  is not the authenticated caller (sign-in, a new account, the command line).
* :class:`Event`: what sinks and subscribers receive.
* :func:`subscribe` / :func:`unsubscribe`: in-process handlers
  ``async (session, event)``, optionally limited to some actions. They run
  inside the transaction of the change, so a handler that enqueues a job or
  writes a row is atomic with it. Automations and notifications plug in here.
* :class:`AuditSink`: the interface of an audit destination. The core sink
  writes ``audit_events`` (``syna.audit``); extensions add more through
  ``registry.add_audit_sink``.
* :class:`RequestContextMiddleware`, :func:`request_context`,
  :func:`set_actor`: the per-request context ``emit`` reads. Authentication
  sets the actor; nothing else needs to touch it.

Actions
-------
An action is a string ``<target>.<verb>``: ``member.change_role``,
``invite.accept``, ``auth.sign_in``. Success or failure is the ``outcome``, not
part of the name. A domain defines its own actions simply by emitting them;
keep ``workspace_id`` set for anything that belongs to a workspace, because
events without one are instance-level and only visible to instance admins.
``metadata`` holds small JSON values that explain the change (``{"from":
"viewer", "to": "editor"}``), never content or secrets.

Content travels in ``payload``: it reaches the subscribers and is never stored
(a title or a text must not end up in the audit log, whose readers may not be
cleared for it). ``audit=False`` skips the audit sinks altogether, for frequent
events that are only signals between domains, such as ``page.change_content``
or the messages of a conversation.
"""

import contextlib
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic_core import to_jsonable_python
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from syna import language
from syna.audit.sink import PostgresAuditSink
from syna.extensions import registry

Outcome = Literal["success", "failure"]


@dataclass(frozen=True, slots=True)
class Event:
    action: str
    occurred_at: datetime
    workspace_id: uuid.UUID | None = None
    actor_user_id: uuid.UUID | None = None
    actor_token_id: uuid.UUID | None = None
    target_type: str | None = None
    target_id: str | None = None
    outcome: Outcome = "success"
    metadata: dict[str, Any] = field(default_factory=dict)
    ip: str | None = None
    # For subscribers only, never stored: it may hold content.
    payload: dict[str, Any] = field(default_factory=dict)


class AuditSink(Protocol):
    async def record(self, session: AsyncSession, event: Event) -> None: ...


Subscriber = Callable[[AsyncSession, Event], Awaitable[None]]

_core_sink = PostgresAuditSink()
_subscribers: list[tuple[Subscriber, frozenset[str] | None]] = []


def subscribe(handler: Subscriber, *, actions: Iterable[str] | None = None) -> None:
    """Call ``handler`` for every event, or only for the given actions."""
    _subscribers.append((handler, frozenset(actions) if actions is not None else None))


def unsubscribe(handler: Subscriber) -> None:
    _subscribers[:] = [entry for entry in _subscribers if entry[0] is not handler]


async def emit(
    session: AsyncSession,
    action: str,
    *,
    workspace_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    outcome: Outcome = "success",
    metadata: dict[str, Any] | None = None,
    actor_user_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
    audit: bool = True,
) -> Event:
    context = request_context()
    event = Event(
        action=action,
        occurred_at=datetime.now(UTC),
        workspace_id=workspace_id,
        actor_user_id=actor_user_id or context.user_id,
        actor_token_id=context.token_id,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        outcome=outcome,
        metadata=to_jsonable_python(metadata or {}),
        ip=context.ip,
        payload=payload or {},
    )
    if audit:
        # The sinks never receive the payload: an extension sink may ship it elsewhere.
        recorded = replace(event, payload={})
        for sink in (_core_sink, *registry.audit_sinks):
            await sink.record(session, recorded)
    for handler, actions in tuple(_subscribers):
        if actions is None or action in actions:
            await handler(session, event)
    return event


# --- Request context --------------------------------------------------------


@dataclass(slots=True)
class RequestContext:
    ip: str | None = None
    user_id: uuid.UUID | None = None
    token_id: uuid.UUID | None = None


_context: ContextVar[RequestContext | None] = ContextVar("syna_request_context", default=None)


def request_context() -> RequestContext:
    """The context of the current request; empty outside a request (jobs, command line)."""
    return _context.get() or RequestContext()


def set_actor(user_id: uuid.UUID, token_id: uuid.UUID | None) -> None:
    """Record the authenticated caller of the current request."""
    context = _context.get()
    if context is not None:
        context.user_id = user_id
        context.token_id = token_id


@contextlib.contextmanager
def acting_as(user_id: uuid.UUID, token_id: uuid.UUID | None) -> Iterator[None]:
    """Record what a job does for a person as theirs, with the credential it works with."""
    token = _context.set(RequestContext(user_id=user_id, token_id=token_id))
    try:
        yield
    finally:
        _context.reset(token)


class RequestContextMiddleware:
    """Opens a fresh context for every HTTP request.

    The client address is the one of the connection. Behind a reverse proxy, run
    uvicorn with ``--proxy-headers`` (and ``--forwarded-allow-ips``) so that it
    is the address of the real client.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        token = _context.set(RequestContext(ip=client[0] if client else None))
        spoken = language.read_by(Headers(scope=scope).get("accept-language", ""))
        try:
            await self.app(scope, receive, send)
        finally:
            language.reset(spoken)
            _context.reset(token)
