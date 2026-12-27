"""Links to the web app: the one place that knows its routes.

Paths start at the root of the web app; :func:`absolute` puts
``SYNA_PUBLIC_BASE_URL`` in front for what leaves the server (e-mails). Every
link the API builds to a screen of the web app (notifications, e-mails, push)
comes from here, and :func:`reference` reads such a link back.

* the notifications of a person in a workspace: ``/w/<workspace slug>/notifications``, and
  their settings: ``/settings/you/notifications``;
* a conversation: ``/w/<workspace slug>/c/<conversation id>``, with
  ``?message=<id>`` to point at a message of its timeline;
* a thread: ``/w/<workspace slug>/c/<conversation id>/t/<thread root id>``, with
  ``?message=<id>`` to point at a reply;
* the scheduled messages of the person: ``/w/<workspace slug>/c/scheduled``;
* a page: ``/w/<workspace slug>/p/<project slug>/pages/<page id>``, with
  ``?thread=<comment thread id>`` to open a comment thread;
* a memory item: ``/w/<workspace slug>/memories/<item id>``, with
  ``?thread=<comment thread id>`` to open a comment thread;
* a request for access: ``/w/<workspace slug>/requests/<request id>``;
* a whiteboard: ``/w/<workspace slug>/p/<project slug>/whiteboards/<whiteboard id>``
  (a database is a page and has the address of one).
"""

import re
import uuid
from urllib.parse import urlencode

from syna.config import get_settings

__all__ = [
    "absolute",
    "access_request",
    "any_page",
    "automation",
    "conversation",
    "email_unsubscribe",
    "memory_item",
    "message",
    "notification_settings",
    "notifications",
    "page",
    "project",
    "reference",
    "report",
    "scheduled_messages",
    "thread",
    "whiteboard",
]


def _query(**values: object) -> str:
    present = {key: str(value) for key, value in values.items() if value is not None}
    return f"?{urlencode(present)}" if present else ""


def conversation(
    workspace_slug: str, conversation_id: uuid.UUID, *, message_id: uuid.UUID | None = None
) -> str:
    return f"/w/{workspace_slug}/c/{conversation_id}" + _query(message=message_id)


def thread(
    workspace_slug: str,
    conversation_id: uuid.UUID,
    root_id: uuid.UUID,
    *,
    message_id: uuid.UUID | None = None,
) -> str:
    return f"/w/{workspace_slug}/c/{conversation_id}/t/{root_id}" + _query(message=message_id)


def message(
    workspace_slug: str,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    thread_root_id: uuid.UUID | None,
) -> str:
    """A message where it is shown: in its thread when it is a reply, else in the timeline."""
    if thread_root_id is not None:
        return thread(workspace_slug, conversation_id, thread_root_id, message_id=message_id)
    return conversation(workspace_slug, conversation_id, message_id=message_id)


def automation(workspace_slug: str, rule_id: uuid.UUID) -> str:
    return f"/w/{workspace_slug}/automations/{rule_id}"


def scheduled_messages(workspace_slug: str) -> str:
    return f"/w/{workspace_slug}/c/scheduled"


def page(
    workspace_slug: str,
    project_slug: str,
    page_id: uuid.UUID,
    *,
    comment_thread_id: uuid.UUID | None = None,
) -> str:
    return f"/w/{workspace_slug}/p/{project_slug}/pages/{page_id}" + _query(
        thread=comment_thread_id
    )


def memory_item(
    workspace_slug: str, item_id: uuid.UUID, *, comment_thread_id: uuid.UUID | None = None
) -> str:
    return f"/w/{workspace_slug}/memories/{item_id}" + _query(thread=comment_thread_id)


def tasks(workspace_slug: str) -> str:
    return f"/w/{workspace_slug}/tasks"


def workspace(workspace_slug: str) -> str:
    return f"/w/{workspace_slug}"


def people(workspace_slug: str) -> str:
    """Who is in the workspace and what each reaches, in its settings."""
    return f"/settings/w/{workspace_slug}/people"


def project(workspace_slug: str, project_slug: str) -> str:
    return f"/w/{workspace_slug}/p/{project_slug}"


def whiteboard(workspace_slug: str, project_slug: str, whiteboard_id: uuid.UUID) -> str:
    return f"/w/{workspace_slug}/p/{project_slug}/whiteboards/{whiteboard_id}"


def any_page(page_id: uuid.UUID) -> str:
    """A page wherever the reader has it: in a project, or shared with them alone."""
    return f"/pages/{page_id}"


def access_request(workspace_slug: str, request_id: uuid.UUID) -> str:
    return f"/w/{workspace_slug}/requests/{request_id}"


def report(workspace_slug: str, report_id: uuid.UUID) -> str:
    return f"/w/{workspace_slug}/reports/{report_id}"


def access_review(workspace_slug: str) -> str:
    """The lists of people somebody has to check."""
    return f"/w/{workspace_slug}/access-review"


def access_reviews(workspace_slug: str) -> str:
    """How the reviews went, for the owners."""
    return f"{people(workspace_slug)}?open=ws.accessReview"


def notifications(workspace_slug: str) -> str:
    return f"/w/{workspace_slug}/notifications"


def notification_settings() -> str:
    return "/settings/you/notifications"


def email_unsubscribe(token: str) -> str:
    """The page that turns notification e-mails off, from the link of an e-mail."""
    return "/email/unsubscribe" + _query(token=token)


def absolute(path: str) -> str:
    """A path of the web app as an address that works outside it."""
    return get_settings().public_base_url.rstrip("/") + path


_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_GLOBAL_CONVERSATION = re.compile(rf"^/messages/({_UUID})/?$", re.IGNORECASE)
_REFERENCE = re.compile(
    rf"^/w/[^/]+/(?:c/(?P<conversation>{_UUID})(?:/t/{_UUID})?"
    rf"|p/[^/]+/pages/(?P<page>{_UUID})"
    rf"|p/[^/]+/whiteboards/(?P<whiteboard>{_UUID})"
    rf"|memories/(?P<memory>{_UUID}))/?$",
    re.IGNORECASE,
)


def reference(path: str) -> tuple[str, uuid.UUID] | None:
    """What a path of the web app shows: ``("conversation" | "page" | "memory" |
    "whiteboard", id)``."""
    if global_thread := _GLOBAL_CONVERSATION.fullmatch(path):
        return "conversation", uuid.UUID(global_thread[1])
    match = _REFERENCE.match(path)
    if match is None:
        return None
    for kind in ("conversation", "page", "memory", "whiteboard"):
        if match.group(kind):
            return kind, uuid.UUID(match.group(kind))
    return None


_SHORT = re.compile(rf"^/(?P<kind>pages|whiteboards|memory)/(?P<id>{_UUID})/?$", re.IGNORECASE)
_PROJECT = re.compile(r"^(?:/settings)?/w/(?P<workspace>[^/]+)/p/(?P<project>[^/]+)(?:/.*)?$")
_SHORT_KINDS = {"pages": "page", "whiteboards": "whiteboard", "memory": "memory"}


def asked_for(path: str) -> tuple[str, uuid.UUID] | tuple[str, str, str] | None:
    """What an address nobody opened is about: as :func:`reference`, also from the short
    addresses, or ``("project", workspace slug, project slug)`` for what is in a project."""
    if found := reference(path):
        return found
    if short := _SHORT.fullmatch(path):
        return _SHORT_KINDS[short["kind"].lower()], uuid.UUID(short["id"])
    if place := _PROJECT.fullmatch(path):
        return "project", place["workspace"], place["project"]
    return None
