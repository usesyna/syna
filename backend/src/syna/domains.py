"""Domain packages.

A domain is a package directly under ``syna`` (``syna/<domain>/``). Nothing is
registered by hand, so two domains never touch the same file: a domain is
picked up by what it contains.

* ``models.py``: its tables. Imported by ``syna.models``, which is what Alembic
  and the tests load.
* ``router.py``: an ``APIRouter`` named ``router``, mounted under ``/api/v1``.
  Handler names are the OpenAPI operation ids and must be unique.
* ``tasks.py``: its background tasks (``syna.jobs``). Imported by the worker
  and before the first job is enqueued.
* ``CAPABILITIES`` in ``__init__.py``: a tuple of names reported by
  ``GET /api/v1/instance``, which the frontend uses to show or hide screens; or
  a ``capabilities()`` function when they depend on the instance settings.
"""

import importlib
import pkgutil
from importlib.util import find_spec
from types import ModuleType

from fastapi import APIRouter

import syna


def names() -> list[str]:
    return sorted(module.name for module in pkgutil.iter_modules(syna.__path__) if module.ispkg)


def _modules(name: str) -> list[ModuleType]:
    """The ``syna.<domain>.<name>`` module of every domain that has one."""
    return [
        importlib.import_module(f"syna.{domain}.{name}")
        for domain in names()
        if find_spec(f"syna.{domain}.{name}") is not None
    ]


def import_models() -> None:
    _modules("models")


def import_tasks() -> None:
    _modules("tasks")


def routers() -> list[APIRouter]:
    return [module.router for module in _modules("router")]


def capabilities() -> list[str]:
    found: list[str] = []
    for domain in names():
        module = importlib.import_module(f"syna.{domain}")
        current = getattr(module, "capabilities", None)
        found.extend(current() if callable(current) else getattr(module, "CAPABILITIES", ()))
    return sorted(found)
