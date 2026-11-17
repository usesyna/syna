"""Extensions: the seam between the core and separately installed packages.

An extension is a Python package that declares an entry point in the
``syna.extensions`` group pointing to a function that takes the registry::

    # pyproject.toml of the extension
    [project.entry-points."syna.extensions"]
    acme = "syna_acme:register"

    # syna_acme/__init__.py
    def register(registry: Registry) -> None:
        registry.add_capability("acme_reports")
        registry.add_router(router)

Public API
----------
* :data:`registry`: the process-wide :class:`Registry`.
* :func:`load_extensions`: call every installed extension once (API, worker
  and command line startup). Returns the names that were loaded.
* :class:`Registry` methods, one per thing an extension can add:

  - ``add_router(router)``: an ``APIRouter`` mounted under ``/api/v1``.
  - ``add_auth_provider(provider)``: a ``syna.auth.providers.AuthProvider``.
  - ``add_audit_sink(sink)``: a ``syna.events.AuditSink``, called for every
    event in addition to the PostgreSQL sink.
  - ``add_scope_policy(policy)``: a ``syna.permissions.ScopePolicy``, AND-ed
    to the base check of every content query.
  - ``add_capability(name)``: reported by ``GET /api/v1/instance``.
  - ``add_task(func, name=..., cron=None, queue="default", retries=5)``: a
    background task (see ``syna.jobs``), periodic when ``cron`` is set.
  - ``add_llm_middleware(middleware)``: a ``syna.llm.middleware.Middleware``
    run around every model call, after the external processing ceiling.

The registry only holds what extensions add: the core works with all of it
empty, and never imports extension code. Core modules read these lists where
they apply them (``syna.events``, ``syna.permissions``, ...). Modules that
introduce a new kind of pluggable piece add their own ``add_*`` method here.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import APIRouter

    from syna.auth.providers import AuthProvider
    from syna.events import AuditSink
    from syna.llm.middleware import Middleware as LlmMiddleware
    from syna.permissions import ScopePolicy

ENTRY_POINT_GROUP = "syna.extensions"


@dataclass(frozen=True, slots=True)
class TaskRegistration:
    func: Callable[..., Awaitable[Any]]
    name: str
    cron: str | None = None
    queue: str = "default"
    retries: int = 5


@dataclass
class Registry:
    routers: list[APIRouter] = field(default_factory=list)
    auth_providers: list[AuthProvider] = field(default_factory=list)
    audit_sinks: list[AuditSink] = field(default_factory=list)
    scope_policies: list[ScopePolicy] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    tasks: list[TaskRegistration] = field(default_factory=list)
    llm_middlewares: list[LlmMiddleware] = field(default_factory=list)

    def add_router(self, router: APIRouter) -> None:
        self.routers.append(router)

    def add_auth_provider(self, provider: AuthProvider) -> None:
        self.auth_providers.append(provider)

    def add_audit_sink(self, sink: AuditSink) -> None:
        self.audit_sinks.append(sink)

    def add_scope_policy(self, policy: ScopePolicy) -> None:
        self.scope_policies.append(policy)

    def add_capability(self, name: str) -> None:
        self.capabilities.append(name)

    def add_task(
        self,
        func: Callable[..., Awaitable[Any]],
        *,
        name: str,
        cron: str | None = None,
        queue: str = "default",
        retries: int = 5,
    ) -> None:
        self.tasks.append(TaskRegistration(func, name, cron, queue, retries))

    def add_llm_middleware(self, middleware: LlmMiddleware) -> None:
        self.llm_middlewares.append(middleware)


registry = Registry()

_loaded: list[str] | None = None


def load_extensions() -> list[str]:
    """Let every installed extension register itself. Safe to call more than once."""
    global _loaded
    if _loaded is None:
        loaded = []
        for entry_point in sorted(entry_points(group=ENTRY_POINT_GROUP), key=lambda ep: ep.name):
            try:
                entry_point.load()(registry)
            except Exception as exc:
                raise RuntimeError(
                    f"Extension {entry_point.name!r} ({entry_point.value}) failed to load"
                ) from exc
            loaded.append(entry_point.name)
        _loaded = loaded
    return _loaded
