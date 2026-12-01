"""The OpenAPI schema, shaped for client generation.

On top of what FastAPI generates:

* every operation declares the errors its dependencies can raise (marked with
  ``syna.errors.declares``) and request validation, with the shared
  ``ErrorResponse`` body; routes declare their own with ``syna.errors.responses``;
* request schemas carry no ``default``, so generators keep those fields
  optional, while every field of a response schema is required, since responses
  always include it. A schema used both ways is split: the request side is
  ``<Name>Input``;
* an operation marked with :data:`SESSION_ONLY` in its ``openapi_extra`` declares the
  browser session as its only authentication.
"""

import copy
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

from syna.errors import STATUS_DESCRIPTIONS, ErrorResponse

REF_PREFIX = "#/components/schemas/"
# ``openapi_extra`` of an operation that refuses personal access tokens.
SESSION_ONLY = {"x-session-only": True}
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_VALIDATION_SCHEMAS = ("HTTPValidationError", "ValidationError")


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for dependency in dependant.dependencies:
        if dependency.call is not None:
            yield dependency.call
        yield from _calls(dependency)


def _error_response(status: int) -> dict[str, Any]:
    return {
        "description": STATUS_DESCRIPTIONS[status],
        "content": {"application/json": {"schema": {"$ref": f"{REF_PREFIX}ErrorResponse"}}},
    }


def _declare_errors(app: FastAPI, document: dict[str, Any]) -> None:
    schemas = document.setdefault("components", {}).setdefault("schemas", {})
    schemas.setdefault(
        "ErrorResponse",
        ErrorResponse.model_json_schema(ref_template=REF_PREFIX + "{model}", mode="serialization"),
    )
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute) or not route.include_in_schema:
            continue
        calls = list(_calls(route.dependant))
        for method in route.methods:
            operation = document["paths"][route.path_format][method.lower()]
            statuses = {status for call in calls for status in getattr(call, "error_statuses", ())}
            if method not in _SAFE_METHODS:
                statuses |= {
                    status for call in calls for status in getattr(call, "write_error_statuses", ())
                }
            for status in sorted(statuses):
                operation["responses"].setdefault(str(status), _error_response(status))
            if "422" in operation["responses"]:
                operation["responses"]["422"] = _error_response(422)
    for name in _VALIDATION_SCHEMAS:
        schemas.pop(name, None)


def _refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith(REF_PREFIX):
            yield ref.removeprefix(REF_PREFIX)
        for value in node.values():
            yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def _closure(roots: set[str], schemas: dict[str, Any]) -> set[str]:
    seen: set[str] = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in seen or name not in schemas:
            continue
        seen.add(name)
        pending.extend(_refs(schemas[name]))
    return seen


def _rename_refs(node: Any, renamed: dict[str, str]) -> Any:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.removeprefix(REF_PREFIX) in renamed:
            return {**node, "$ref": REF_PREFIX + renamed[ref.removeprefix(REF_PREFIX)]}
        return {key: _rename_refs(value, renamed) for key, value in node.items()}
    if isinstance(node, list):
        return [_rename_refs(value, renamed) for value in node]
    return node


def _as_input(schema: dict[str, Any], renamed: dict[str, str]) -> dict[str, Any]:
    schema = _rename_refs(copy.deepcopy(schema), renamed)
    for prop in schema.get("properties", {}).values():
        prop.pop("default", None)
    return schema


def _as_output(schema: dict[str, Any]) -> dict[str, Any]:
    schema = copy.deepcopy(schema)
    if "properties" in schema:
        schema["required"] = list(schema["properties"])
    return schema


def _separate_inputs(document: dict[str, Any]) -> None:
    schemas = document.get("components", {}).get("schemas", {})
    operations = [
        operation for path in document.get("paths", {}).values() for operation in path.values()
    ]
    inputs = _closure(
        {ref for op in operations for ref in _refs(op.get("requestBody", {}))}, schemas
    )
    outputs = _closure(
        {ref for op in operations for ref in _refs(op.get("responses", {}))}, schemas
    )

    renamed: dict[str, str] = {}
    changed = True
    while changed:
        changed = False
        for name in sorted((inputs & outputs) - renamed.keys()):
            if _as_input(schemas[name], renamed) != _as_output(schemas[name]):
                renamed[name] = f"{name}Input"
                changed = True

    originals = {name: schemas[name] for name in inputs | outputs}
    for name in inputs:
        schemas[renamed.get(name, name)] = _as_input(originals[name], renamed)
    for name in outputs:
        schemas[name] = _as_output(originals[name])
    for operation in operations:
        if "requestBody" in operation:
            operation["requestBody"] = _rename_refs(operation["requestBody"], renamed)
    document["components"]["schemas"] = dict(sorted(schemas.items()))


def _declare_session_only(document: dict[str, Any]) -> None:
    for operations in document["paths"].values():
        for operation in operations.values():
            if operation.pop("x-session-only", False):
                operation["security"] = [{"APIKeyCookie": []}]


def openapi(app: FastAPI) -> dict[str, Any]:
    """Replacement of ``app.openapi``: FastAPI's schema with the changes above."""
    document = FastAPI.openapi(app)
    # FastAPI caches its schema and builds a new one when routes are added.
    if getattr(app.state, "shaped_openapi", None) is not document:
        _declare_errors(app, document)
        _separate_inputs(document)
        _declare_session_only(document)
        app.state.shaped_openapi = document
    return document
