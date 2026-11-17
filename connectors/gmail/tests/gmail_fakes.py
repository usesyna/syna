"""Gmail API objects and a mocked Gmail, trimmed to the fields the connector reads."""

import base64
from typing import Any

from syna_connector_gmail import GmailConnector
from syna_connector_google_common.testing import add_token, service_account_key
from syna_connector_sdk.testing import ConnectorTester, MockSource

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
MAILBOX = "ada@acme.example"
CONFIG = {"auth": "service_account", "impersonate": MAILBOX}
SECRETS = {"service_account_json": service_account_key()}
SYNA = "Label_1"
LABELS = [
    {"id": "INBOX", "name": "INBOX", "type": "system"},
    {"id": "SPAM", "name": "SPAM", "type": "system"},
    {"id": "TRASH", "name": "TRASH", "type": "system"},
    {"id": SYNA, "name": "syna", "type": "user"},
    {"id": "Label_2", "name": "Clients/Acme", "type": "user"},
]
#: 2026-03-02 10:00 UTC, in milliseconds.
MONDAY = 1772445600000


def b64(text: str | bytes) -> str:
    data = text.encode() if isinstance(text, str) else text
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def part(mime_type: str, text: str, *, charset: str = "UTF-8", **extra: Any) -> dict[str, Any]:
    return {
        "mimeType": mime_type,
        "filename": "",
        "headers": [{"name": "Content-Type", "value": f"{mime_type}; charset={charset}"}],
        "body": {"size": len(text), "data": b64(text)},
        **extra,
    }


def attachment(name: str) -> dict[str, Any]:
    return {
        "mimeType": "application/pdf",
        "filename": name,
        "headers": [],
        "body": {"size": 1000, "attachmentId": f"att-{name}"},
    }


def message(
    message_id: str,
    *,
    sender: str = "Grace Hopper <grace@acme.example>",
    to: str = f"Ada Lovelace <{MAILBOX}>",
    subject: str = "Q3 plan",
    text: str | None = "Hello Ada,\n\nthe plan is attached.",
    html: str | None = None,
    labels: tuple[str, ...] = (SYNA, "INBOX"),
    sent: int = MONDAY,
    attachments: tuple[str, ...] = (),
    **headers: str,
) -> dict[str, Any]:
    bodies = []
    if text is not None:
        bodies.append(part("text/plain", text))
    if html is not None:
        bodies.append(part("text/html", html))
    payload: dict[str, Any] = {"mimeType": "multipart/alternative", "filename": "", "parts": bodies}
    if attachments:
        payload = {
            "mimeType": "multipart/mixed",
            "filename": "",
            "parts": [payload, *(attachment(name) for name in attachments)],
        }
    all_headers = {
        "From": sender,
        "To": to,
        "Subject": subject,
        "Message-ID": f"<{message_id}@mail.acme.example>",
        **{name.replace("_", "-"): value for name, value in headers.items()},
    }
    payload["headers"] = [{"name": name, "value": value} for name, value in all_headers.items()]
    return {
        "id": message_id,
        "labelIds": list(labels),
        "internalDate": str(sent),
        "payload": payload,
    }


def thread(thread_id: str, *messages: dict[str, Any]) -> dict[str, Any]:
    messages = messages or (message(f"{thread_id}m1"),)
    return {
        "id": thread_id,
        "historyId": "900",
        "messages": [{**m, "threadId": thread_id} for m in messages],
    }


def listing(*thread_ids: str, token: str | None = None, estimate: int | None = None) -> dict:
    page: dict[str, Any] = {"threads": [{"id": thread_id} for thread_id in thread_ids]}
    if token:
        page["nextPageToken"] = token
    page["resultSizeEstimate"] = len(thread_ids) if estimate is None else estimate
    return page


def gmail(*threads: dict[str, Any], history_id: str = "1000") -> MockSource:
    """A mailbox whose 'syna' label holds ``threads``; without any, the test lists them."""
    source = MockSource()
    add_token(source)
    source.add("GET", f"{GMAIL}/profile", json={"emailAddress": MAILBOX, "historyId": history_id})
    source.add("GET", f"{GMAIL}/labels", json={"labels": LABELS})
    if threads:
        source.add(
            "GET",
            f"{GMAIL}/threads",
            params={"labelIds": SYNA},
            json=listing(*(t["id"] for t in threads)),
        )
    for data in threads:
        source.add("GET", f"{GMAIL}/threads/{data['id']}", params={"format": "full"}, json=data)
    return source


def history(
    source: MockSource,
    start: str,
    records: list[dict[str, Any]],
    *,
    following: str | None = None,
    latest: str = "2000",
) -> None:
    page: dict[str, Any] = {"history": records, "historyId": latest}
    if following:
        page["nextPageToken"] = following
    params = {"startHistoryId": start}
    source.add("GET", f"{GMAIL}/history", params=params, json=page)


def added(record_id: str, thread_id: str) -> dict[str, Any]:
    return {"id": record_id, "messagesAdded": [{"message": {"id": "m", "threadId": thread_id}}]}


def label_removed(record_id: str, thread_id: str, label: str = SYNA) -> dict[str, Any]:
    return {
        "id": record_id,
        "labelsRemoved": [{"message": {"id": "m", "threadId": thread_id}, "labelIds": [label]}],
    }


def deleted(record_id: str, thread_id: str) -> dict[str, Any]:
    return {"id": record_id, "messagesDeleted": [{"message": {"id": "m", "threadId": thread_id}}]}


def synced(history_id: str = "1000", **selection: Any) -> dict[str, Any]:
    """The cursor after a first sync of the 'syna' label."""
    return {
        "selection": {"labels": ["syna"], "query": "", **selection},
        "history_id": history_id,
    }


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        GmailConnector(), source=source, config={**CONFIG, **config}, secrets=SECRETS
    )


def queries(source: MockSource, path: str) -> list[dict[str, str]]:
    return [
        dict(r.url.params) for r in source.requests if r.url.path == f"/gmail/v1/users/me{path}"
    ]
