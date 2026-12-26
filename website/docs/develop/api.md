---
title: HTTP API
description: The REST API under /api/v1, where its OpenAPI schema lives, how to authenticate, how errors look, and how to push content with the ingest API.
---

Everything the web interface does goes through the HTTP API under `/api/v1`. Scripts and integrations use the same API with a personal access token, under the same access rules.

## The schema

- `GET /api/v1/openapi.json` serves the OpenAPI schema of the running instance.
- `GET /api/v1/docs` serves interactive documentation where you can try requests.
- The repository keeps the schema in `backend/openapi.json`; `make openapi` regenerates it after an endpoint changes.

Operation ids are the names of the handlers, so generated clients get stable, readable method names.

## Authentication

Two ways, never both needed:

- **A personal access token**, sent as `Authorization: Bearer <token>`. It acts as its owner, narrowed by its own limits (workspace, projects, maximum level, read-only). See [Agent server](agent-server.md#create-a-token) for creating one. A read-only token gets `403` with the code `auth.token_read_only` on anything but `GET`, `HEAD` and `OPTIONS`.
- **The browser session cookie**, used by the web interface. Writes that carry it are refused when they come from another origin.

When a request carries a token, the token wins over the cookie.

Some operations need a signed-in browser session and refuse tokens on purpose, because a stolen token should not be able to widen access: creating tokens, inviting admins or granting clearance above Public, raising a clearance, opening a private project to the workspace, widening public links, raising the external processing ceiling, pressing a bot's button, inviting anyone (people or guests) and new invitation links, creating and rotating bot tokens, workspace exports, arranging favourites, status, pausing notifications and the words that notify you, and everything the instance admin does. A token gets `403` with `auth.session_required`.

## Errors

Errors have one shape:

```json
{"detail": "Plain sentence for a person.", "code": "page.version_conflict", "params": {}}
```

Match on `code`: it never changes once published. `detail` may be reworded. `params` carries values that explain the error, such as a limit. Something you cannot access is answered like something that does not exist.

## Pushing content: the ingest API

The ingest API stores items in the memory of a project, from any script or system. It takes a session or a read-write token with the editor role or above in the project.

```bash
curl -X POST https://syna.example.com/api/v1/ingest/batch \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "client_name": "deploy-bot",
    "items": [{
      "project_id": "<project id>",
      "external_id": "deploy-481",
      "title": "Deploy 481 finished",
      "body": "Version 2.4.1 is live.",
      "item_type": "document"
    }]
  }'
```

| Field | Required | Meaning |
| --- | --- | --- |
| `project_id` | yes | The project to store the item in. |
| `title` | yes | Up to 500 characters. |
| `body` | yes | Text or Markdown, up to 1,000,000 characters. |
| `external_id` | no | Your identifier, up to 512 characters. Sending it again updates the same item. |
| `url` | no | Where a person opens the original, up to 2,048 characters. |
| `item_type` | no | A lowercase name such as `document` (the default), `ticket` or `email`: letters, digits and underscores, starting with a letter, up to 64 characters. |
| `client_name` | no | The name of the system sending it, up to 120 characters, kept with the item. |
| `metadata` | no | A JSON object kept with the item. |
| `level_rank` | no | The level, within your clearance. Without it the item takes the project's default level. It applies when the item is created: ingesting again never changes a level. |

`POST /api/v1/ingest` takes one item and answers `201` when it creates it, or `200` when the `external_id` was ingested before (the answer's `outcome` says `updated` or `unchanged`). `POST /api/v1/ingest/batch` takes 1 to 100 items and stores all of them or none; each result says whether the item was `created`, `updated` or `unchanged`, with the stored item. Unknown fields are rejected.

Ingested text is treated as untrusted data in every prompt, like everything a connector imports.

For a system that can only send a webhook, a [webhook connection](../connectors/webhook.md) is often simpler: it accepts any JSON at its own address and maps the fields for you.

## Webhooks of connections

A connection whose connector takes webhooks receives events at `POST /api/v1/hooks/{hook_id}`, an unguessable address shown in its settings, while it is active or stopped in `error`. The connector authenticates each request (usually with a signature) before anything is read. Answers: `202` accepted, `200` for a delivery already received, `400` a body that is not JSON or lacks a header the source always sends, `401` not authenticated, `404` no connection takes deliveries at that address (a draft, a paused connection, a connector without webhooks), `413` too large (the limit is 16 MiB), `422` a payload the connector rejects, `500` a delivery that could not be processed. See [Connectors](../connectors/index.md).

## Realtime documents

Pages and whiteboards are edited collaboratively over WebSockets with the protocol of the standard `y-websocket` provider:

- `WS /api/v1/realtime/pages/{page_id}`: the document lives in the XML fragment `document-store` of the Yjs document.
- `WS /api/v1/realtime/whiteboards/{whiteboard_id}`: the scene lives in the root maps `elements` and `files`.

The browser authenticates with the session cookie, and the server stamps each client's identity into its presence state. Viewers receive the document but their changes are dropped. Close codes: `4401` not signed in, `4403` no access, `4413` too large, `4429` too many messages. A client should not reconnect after any of them. The size and rate limits are the `SYNA_REALTIME_MAX_UPDATE_BYTES`, `SYNA_REALTIME_MAX_DOCUMENT_BYTES`, `SYNA_REALTIME_MAX_MESSAGES_PER_SECOND`, `SYNA_REALTIME_MAX_AWARENESS_BYTES` and `SYNA_REALTIME_MAX_AWARENESS_CLIENTS` settings.

Scripts that do not speak Yjs use `GET /api/v1/pages/{page_id}/content`, which returns the page's `version`, its plain text and, for a doc page, its document as JSON, and `PUT` on the same address, which replaces the content of a doc page with plain text, one paragraph per line, up to 1,000,000 characters. A write needs the `base_version` read before and fails with `409` when the page changed since.

## Other entry points

- [Agent server](agent-server.md): the Model Context Protocol at `/mcp`, for agents.
- `GET /api/v1/instance`: whether setup is still required, the edition and the capabilities of the instance.
- `GET /api/v1/health`: answers when the API can reach its database.
