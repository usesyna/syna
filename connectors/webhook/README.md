# Syna webhook connector

Receives JSON pushed by any system (a CI pipeline, a form, a script) and keeps each request as one item in the memory of the workspace. It has no sync: content arrives only when the sender pushes it.

## Sending an event

Send a `POST` request with a JSON object to the address shown in the connection. With the default settings the body is signed with HMAC-SHA256 using the secret of the connection, and the hexadecimal result goes in the `X-Syna-Signature` header:

```bash
BODY='{"title":"Deploy 481 finished","body":"Version 2.4.1 is live."}'
SIGNATURE=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)
curl -X POST "$WEBHOOK_URL" \
  -H "Content-Type: application/json" \
  -H "X-Syna-Signature: $SIGNATURE" \
  -d "$BODY"
```

With the `bearer` authentication the secret is sent as it is, which is simpler but exposes it in every request:

```bash
curl -X POST "$WEBHOOK_URL" -H "Authorization: Bearer $SECRET" -H "Content-Type: application/json" -d "$BODY"
```

A request that is not authenticated is refused before its content is read.

## Payload

| Field         | Required          | Meaning                                                                 |
| ------------- | ----------------- | ----------------------------------------------------------------------- |
| `title`       | one of the two    | Short title. Without it, the first line of the body is used.            |
| `body`        | one of the two    | Main text, Markdown or plain.                                           |
| `external_id` | no                | Identifier in the sending system. Sending it again updates the item; without it, each different payload is a new item. |
| `url`         | no                | Link to the original (`http` or `https`).                               |
| `occurred_at` | no                | ISO 8601 date and time (UTC when no offset is given) or seconds since 1970. |
| `metadata`    | no                | A JSON object kept with the item.                                       |

When the sender cannot change its format, the field mapping of the connection tells where to read each field, with dots for nested values: `event.summary`, `data.lines.0.text`.

## Settings

| Setting             | Default            | Meaning                                                        |
| ------------------- | ------------------ | -------------------------------------------------------------- |
| `authentication`    | `signature`        | `signature` (HMAC-SHA256 of the body) or `bearer`.             |
| `signature_header`  | `X-Syna-Signature` | Header carrying the signature; a leading `sha256=` is accepted. |
| `delivery_header`   | `X-Syna-Delivery`  | Optional unique identifier of the request. A repeated identifier is ignored, which protects against replayed requests. |
| `max_payload_bytes` | `1048576`          | Larger requests are refused with status 413.                   |
| `mapping`           | field names above  | Where to read each field in the payload.                       |

The secret must be at least 16 characters long.

## Answers

`401` not authenticated, `413` too large, `400` not JSON, `422` JSON that cannot become an item (no title and no body, unreadable date).

## Tests

From the repository root:

```bash
uv run --package syna-connector-webhook pytest connectors/webhook
```
