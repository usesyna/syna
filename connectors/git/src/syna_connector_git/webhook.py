"""Push notifications from any Git host: authentication, delivery id and pushed branches.

Hosts authenticate their requests in one of three ways, all checked against the webhook
secret of the connection:

- an HMAC-SHA256 hex signature of the body: ``X-Hub-Signature-256`` (GitHub, Gitea, Forgejo),
  ``X-Hub-Signature`` (Bitbucket Cloud and Data Center), ``X-Gitea-Signature``,
  ``X-Forgejo-Signature``, ``X-Gogs-Signature``; a ``sha256=`` prefix is accepted;
- the secret itself in ``X-Gitlab-Token`` (GitLab);
- the secret as the password of HTTP basic authentication (Azure DevOps).
"""

import base64
import binascii
import hashlib
from typing import Any

from syna_connector_sdk import WebhookRequest, secrets_equal, verify_hmac_sha256

SIGNATURE_HEADERS = (
    "X-Hub-Signature-256",
    "X-Hub-Signature",
    "X-Gitea-Signature",
    "X-Forgejo-Signature",
    "X-Gogs-Signature",
)
TOKEN_HEADER = "X-Gitlab-Token"
#: In order of preference: the first present identifies the delivery, retries included.
DELIVERY_HEADERS = (
    "X-GitHub-Delivery",
    "X-Gitea-Delivery",
    "X-Forgejo-Delivery",
    "X-Gogs-Delivery",
    "Webhook-Id",
    "Idempotency-Key",
    "X-Gitlab-Event-UUID",
    "X-Request-UUID",
    "X-Request-Id",
)
EVENT_HEADERS = ("X-GitHub-Event", "X-Gitea-Event", "X-Forgejo-Event", "X-Gogs-Event")


def authentic(secret: str, request: WebhookRequest) -> bool:
    """Whether the request carries a valid signature or the shared secret."""
    for name in SIGNATURE_HEADERS:
        value = (request.header(name) or "").strip()
        method, separator, digest = value.partition("=")
        if separator:
            if method.lower() != "sha256":
                continue  # A SHA-1 signature is not accepted.
            value = digest
        if verify_hmac_sha256(secret, request.body, value):
            return True
    if secrets_equal(secret, request.header(TOKEN_HEADER)):
        return True
    scheme, _, credentials = (request.header("Authorization") or "").partition(" ")
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(credentials.strip(), validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            return False
        return secrets_equal(secret, decoded.partition(":")[2])
    return False


def delivery_id(request: WebhookRequest) -> str:
    """The host's identifier of the delivery, or a digest of the body when it sends none."""
    for name in DELIVERY_HEADERS:
        value = (request.header(name) or "").strip()
        if value:
            return f"{name.lower()}:{value}"[:255]
    return f"sha256:{hashlib.sha256(request.body).hexdigest()}"


def is_ping(request: WebhookRequest) -> bool:
    """The test request a host sends when the webhook is created."""
    return any((request.header(name) or "").lower() == "ping" for name in EVENT_HEADERS) or (
        request.header("X-Event-Key") == "diagnostics:ping"
    )


def pushed_branches(payload: Any) -> set[str] | None:
    """Branches a push payload names, or None when it names no reference at all.

    An empty set means the payload names only references that are not branches, like tags.
    """
    if not isinstance(payload, dict):
        return None
    resource = payload.get("resource")
    refs = [
        # GitHub, GitLab, Gitea, Forgejo and Gogs.
        payload.get("ref"),
        # Bitbucket Data Center.
        *(change.get("refId") for change in _dicts(payload.get("changes"))),
        # Azure DevOps.
        *(
            update.get("name")
            for update in _dicts(resource.get("refUpdates") if isinstance(resource, dict) else None)
        ),
    ]
    refs = [ref for ref in refs if isinstance(ref, str) and ref.startswith("refs/")]
    branches = {ref.removeprefix("refs/heads/") for ref in refs if ref.startswith("refs/heads/")}
    named = bool(refs)
    # Bitbucket Cloud.
    push = payload.get("push")
    for change in _dicts(push.get("changes") if isinstance(push, dict) else None):
        for state in (change.get("new"), change.get("old")):
            if isinstance(state, dict) and isinstance(state.get("name"), str):
                named = True
                if state.get("type") == "branch":
                    branches.add(state["name"])
    return branches if named else None


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []
