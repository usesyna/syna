---
title: Webhook connector
nav: Webhook
description: Receive JSON pushed by any system, such as a CI pipeline, a form or a script, and keep each request as one item.
---

The Webhook connector receives JSON pushed by any system (a CI pipeline, a form, a script) and keeps each request as one item in the memory of the workspace. It has no sync: content arrives only when the sender pushes it. It has no actions. For the setup steps and rules shared by all connections, see the [overview](index.md).

## What it needs

The connection needs one secret (`secret`), shared with the sending system. It must be at least 16 characters long. Use a long random value. Nothing else is required: the address to send to is shown in the connection.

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

With the `bearer` authentication the secret is sent as it is. This is simpler but exposes the secret in every request:

```bash
curl -X POST "$WEBHOOK_URL" -H "Authorization: Bearer $SECRET" -H "Content-Type: application/json" -d "$BODY"
```

A request that is not authenticated is refused before its content is read.

## Payload

| Field | Required | Meaning |
| --- | --- | --- |
| `title` | One of the two | Short title. Without it, the first line of the body is used. |
| `body` | One of the two | Main text, Markdown or plain. |
| `external_id` | No | Identifier in the sending system. Sending it again updates the item. Without it, each different payload is a new item. |
| `url` | No | Link to the original (`http` or `https`). |
| `occurred_at` | No | ISO 8601 date and time (UTC when no offset is given) or seconds since 1970. |
| `metadata` | No | A JSON object kept with the item. |

When the sender cannot change its format, the field mapping of the connection tells where to read each field, with dots for nested values: `event.summary`, `data.lines.0.text`.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Authentication (`authentication`) | `signature` | `signature` (HMAC-SHA256 of the body) or `bearer`. |
| Signature header (`signature_header`) | `X-Syna-Signature` | Header carrying the signature. A leading `sha256=` is accepted. |
| Delivery header (`delivery_header`) | `X-Syna-Delivery` | Optional unique identifier of the request. A repeated identifier is ignored, which protects against replayed requests. |
| Size limit (`max_payload_bytes`) | 1,048,576 (1 MiB) | Larger requests are refused with status 413. The largest value you can set is 16 MiB. |
| Field mapping (`mapping`) | the field names above | Where to read each field in the payload: `title`, `body`, `external_id`, `url`, `occurred_at` and `metadata`. |

## What is imported

Each request becomes one item of type `document`, with the title, body, link and date from the payload, and the `metadata` object kept as it was sent. The identifier is `external_id` when the payload has one. Without it, the identifier comes from a digest of the request body, so the same payload sent twice is the same item and a different payload is a new item.

## Restricted content

The connector never marks items as restricted. The sender decides what to push, and the project and confidentiality level of the connection decide who can read it. Choose them for the most sensitive thing the sender might push.

## Answers

| Status | Meaning |
| --- | --- |
| `202` | Accepted. |
| `200` | A delivery with the same identifier was already received. |
| `401` | Not authenticated. |
| `413` | Too large. |
| `400` | Not JSON. |
| `422` | JSON that cannot become an item (no title and no body, unreadable date). |

## Deletions

The connector never removes items by itself. There is no sync to compare against, so what was pushed stays until you remove the connection with its items (see the [overview](index.md#removing-a-connection)).

## Limits

- No sync: content arrives only when the sender pushes it.
- Requests larger than the Size limit are refused, and no request can be larger than 16 MiB.
- The secret must be at least 16 characters.
