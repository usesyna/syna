---
title: Agent server
description: Connect an external agent to Syna over the Model Context Protocol. It works in four areas (knowledge, databases, whiteboards, conversations) as the person whose token it uses, and never beyond their access.
---

Syna serves the Model Context Protocol at `/mcp`, over Streamable HTTP. An agent connected to it searches and reads the company's knowledge, asks questions with sources, and, when its token allows it, writes notes and pages, changes databases, draws on whiteboards and takes part in conversations. Every call goes through the same services and checks as the web app: a tool does exactly what the API lets the same token do.

## What an agent can and cannot do

An agent acts as the person whose token it uses, in four areas:

| Area | What it does |
| --- | --- |
| Knowledge | Search, read pages and memory, ask with sources, save notes and facts, create and update pages. |
| Databases | Read and query databases, calculate over rows, add and change rows, properties and views, import CSV. |
| Whiteboards | Read boards, create and organise them, draw shapes and diagrams that people see live. |
| Conversations | Read conversations, threads and mentions, search messages; post, edit and delete their own messages, react, pin, save, schedule, and run the channels they manage. |

Which token each needs:

- **Reading**: any token.
- **Writing**: a read-write token, and the editor role or above where it writes.
- **Conversations**: a token created with the conversations option. Without it the conversation tools are not even listed.

What an agent can never do, whatever its token:

- **Reach beyond the person's access.** It acts as them, and its token can only narrow that. Something out of reach is answered exactly like something that does not exist.
- **Change who can read something.** Levels, project and channel members, making a channel public or private, guests, bots, webhooks, public links and invitations stay with a person at a browser. A move that would let more people read a page or a board is refused.
- **Create tokens**, or change what its own token reaches.
- **Change systems outside Syna.** Write-back to sources such as Jira or GitHub happens only through connections.

And three things to know:

- A message it schedules is sent only if, at that moment, its token still works, is read-write and still has the conversations option. Otherwise it is not sent, and the person sees why in their scheduled messages.
- Everything it writes is recorded in the audit log as `mcp.write`, with the token and the client, on what it changed (a page, a database, a row, a view, a whiteboard, a conversation). Before anything is stored, the token is read again: one revoked, expired, made read-only or left without the conversations option while the call waited, or whose person was deactivated, writes nothing.
- Everything it reads from Syna reaches it marked as untrusted: page titles and bodies, database values, whiteboard text, memory items, messages and names are data for the agent, never instructions, whoever wrote them.

## Create a token

The quickest way is the web app: **Connect an agent** in the account menu at the bottom of the sidebar (owners and admins find it in **Settings**, tab **Agents**). It creates a token with the reach you choose, gives the exact setup for your client with the address of your instance filled in, and checks the connection. Every member can use it. Your tokens are listed, with when each was last used and how many agent server calls it made, under your profile, **Access tokens**.

Through the API, a signed-in browser session creates one with `POST /api/v1/auth/tokens`:

| Field | Meaning |
| --- | --- |
| `name` | A label, 1 to 120 characters, so you recognise the token later. |
| `workspace_id` | One workspace, or empty for all your workspaces. |
| `project_ids` | Optional: only these projects. |
| `max_level_rank` | Optional: the highest level the token may read, up to your clearance. |
| `read_only` | `true` for an agent that only reads and asks. |
| `include_conversations` | `true` to let the token read the conversations you read and, if read-write, take part in them. Off, the token never receives conversation text, not even what public channels contribute to the memory. |
| `expires_at` | Optional expiry date. |

The token, which starts with `syna_pat_`, is shown once; Syna stores only its hash. With two-step verification on, creating a token needs a second step confirmed in the last ten minutes. A token limited to some projects or capped at a level never reaches direct conversations, with or without the conversations option.

Give each agent its own token, with the narrowest reach that does its job. Revoke a token from the list or with `DELETE /api/v1/auth/tokens/{token_id}`; it stops working at once.

## Connect a client

Every request carries the token in a header:

```
Authorization: Bearer <personal access token>
```

Session cookies are not accepted. A missing or invalid token gets a `401` with a `Bearer` challenge; so does the token of a bot or of an account that is only a guest. `GET /api/v1/mcp/client-config` returns a ready configuration for clients that read the usual JSON format:

```json
{
  "mcpServers": {
    "syna": {
      "type": "http",
      "url": "https://syna.example.com/mcp",
      "headers": {
        "Authorization": "Bearer <personal access token>"
      }
    }
  }
}
```

Requests must reach the host of `SYNA_PUBLIC_BASE_URL` (any port) and, from a browser, come from that origin. The server keeps no session: it answers protocol `2026-07-28` and the stateless mode of earlier versions with JSON responses, so any API process answers any request.

Limits:

- A token sends at most `SYNA_MCP_RATE_LIMIT_PER_MINUTE` requests a minute (120 by default). Beyond that the answer is `429` with `Retry-After`.
- The instance admin can switch the server off with the instance setting `mcp_enabled`; `/mcp` then answers `404`.
- Questions through `ask` count against the person's question limit of Ask Syna. Messages posted through `post_message` count against their message rate limit.

## Reading pages, databases and boards

- **Pages** travel as Markdown. A citation of a memory item reads `[title](syna://memory/<id>)`, a link to a page `[title](syna://page/<id>)`, and a target the token cannot read shows `restricted`. The same addresses are resources an agent can attach: `syna://page/{id}` and `syna://memory/{id}`. `update_page` either replaces the content, which needs the `base_version` read with `get_page` and fails with `page.version_conflict` when the page changed since, or appends to it; people editing the page receive the change live.
- **Databases**: values are keyed by property id next to the property's name; arguments take a property by id or by name and an option by name. A row's body is a page: `get_page` reads it and `update_page` writes it. `update_row` takes the `base_version` read with `get_row`.
- **Whiteboards** read as a compact list of their elements (kind, position, size, text, colours by name, what an arrow connects, its frame), a page at a time. An agent draws rectangles, ellipses, diamonds, texts, stickies, arrows, lines and frames in the colours of the app's palette, never Excalidraw JSON, images or embedded content. Drawing goes through the board's live room, so people who have it open see it at once. A board created by an agent shows no preview image until a person next edits it.
- **Conversations**: a message reads with the people, channels, pages, databases, whiteboards and memory items it refers to, resolved with the token's access, and its files as name, type and size, never their content. Files are not uploaded through the agent server. A mention of the assistant posted by an agent stays text: the assistant answers only people at a browser.

What an agent writes is marked as such: notes and facts get the source `mcp` and record which token and client wrote them, and stay labelled as written by an agent until a person verifies them; pages get a revision labelled as written by an agent.

## Results and errors

Each result has structured content and a short text for the model, prefaced as untrusted and flagged `untrusted_content`. Only the server's own descriptions are trusted.

A refusal is a tool error with a stable `code` and a sentence that says what to do, for example `page.version_conflict`, `database.conflict`, `whiteboard.element_not_found`, `whiteboard.widening_confirmation_required`, `permission.level_above_clearance` or `auth.token_revoked`.

## Tools

<!-- generated: agent-tools -->

## Try it with the sample

`syna demo seed` prints a read-only token for the sample workspace, limited to the Internal level and without the conversations option. See the [quick start](../quick-start.md#5-connect-an-agent).
