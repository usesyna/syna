"""The routes of the application, for the tests that call every one of them.

Recent FastAPI versions wrap included routers: ``iter_route_contexts`` yields
each route with its full path, whatever the nesting.
"""

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from fastapi.routing import APIRoute, iter_route_contexts

from syna.main import app

PUBLIC_FORM_AND_SITE_ROUTES = {
    ("GET", "/public/forms/{token}"),
    ("POST", "/public/forms/{token}/submissions"),
    ("GET", "/public/sites/{slug}"),
    ("GET", "/public/sites/{slug}/items/{item_id}"),
    ("GET", "/public/sites/{slug}/search"),
    ("GET", "/public/sites/{slug}/attachments/{attachment_id}"),
    ("POST", "/public/sites/{slug}/visits"),
    ("GET", "/public/sites/check/s/{path}"),
}

MEMBER_FORM_AND_SITE_ROUTES = {
    ("GET", "/databases/{database_id}/forms/{view_id}"),
    ("PUT", "/databases/{database_id}/forms/{view_id}"),
    ("PATCH", "/databases/{database_id}/forms/{view_id}/accepting"),
    ("GET", "/databases/{database_id}/forms/{view_id}/public-preview"),
    ("POST", "/databases/{database_id}/forms/{view_id}/public-link"),
    ("DELETE", "/databases/{database_id}/forms/{view_id}/public-link"),
    ("GET", "/database-forms/{view_id}"),
    ("POST", "/database-forms/{view_id}/submissions"),
    ("GET", "/projects/{project_id}/site"),
    ("POST", "/projects/{project_id}/site/preview"),
    ("PUT", "/projects/{project_id}/site"),
    ("DELETE", "/projects/{project_id}/site"),
}


@dataclass(frozen=True)
class Route:
    method: str
    # The path template under /api/v1.
    path: str
    endpoint: Callable[..., object]

    def url(self, values: Mapping[str, str]) -> str:
        """The path with its parameters from ``values``, a fresh id for the others."""
        return re.sub(
            r"\{(\w+)(?::\w+)?\}",
            lambda match: values.get(match.group(1), str(uuid.uuid4())),
            self.path,
        )


def api_routes() -> list[Route]:
    """Every method of every API route of the application."""
    found = []
    for context in iter_route_contexts(app.routes):
        if not isinstance(context.original_route, APIRoute):
            continue
        path = context.path_format.removeprefix("/api/v1")
        for method in sorted(context.methods - {"HEAD", "OPTIONS"}):
            found.append(Route(method, path, context.original_route.endpoint))
    return found
