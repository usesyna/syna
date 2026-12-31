---
title: MCP server for Claude, ChatGPT and other agents
nav: Agent server (MCP)
description: Connect an external agent to Syna over the Model Context Protocol. The token’s scope and the person’s role determine what the agent can read and change.
---

Syna serves the Model Context Protocol at `/mcp`, over Streamable HTTP. An agent connected to it searches and reads the company's knowledge, asks questions with sources, and, when its token allows it, writes notes and pages, changes databases, draws on whiteboards and takes part in conversations. Every call goes through the same services and checks as the web app: a tool does exactly what the API lets the same token do.

## What an agent can and cannot do

An agent acts as the person whose token it uses, within the scope of that token:

| Area | What it does |
| --- | --- |
| Knowledge | Search, read pages and memory, ask with sources, save notes and facts, approve or reject waiting facts. |
| Pages | Create, update, move, duplicate, lock and trash pages, read their revisions and visits, suggest edits, make HTML pages. |
| Databases | Read and query databases, calculate over rows, add and change rows, properties and views, merge duplicates, import CSV, look up addresses. |
| Files and comments | Upload files into pages and rows, list and trash files, read and write comments. |
| Automations | Create, change, run and resume [rules](../use/rules.md) within the token's limits. |
| Whiteboards | Read boards, create and organise them, draw shapes and diagrams that people see live. |
| Conversations | Read conversations, threads and mentions, search messages, list files and calls; post, edit and delete their own messages, react, pin, save, schedule, forward, make rows from messages, run polls, open the chat of a row, and run the channels they manage. Workspace admins' agents manage mention groups. |

Which token each needs:

- **Reading**: any token.
- **Writing**: a read-write token and the role required for the action. Viewers can comment. Editors can raise the level of uploaded files within their clearance in company workspaces. Project admins can permanently delete pages and rows listed in the trash.
- **Conversations**: a token created with the conversations option. Without it the conversation tools are not even listed.

What an agent can never do, whatever its token:

- **Reach beyond the person's access.** It acts as them, and its token can only narrow that. Something out of reach is answered exactly like something that does not exist.
- **Widen access.** Lowering levels, changing project and channel membership, making a channel public or private, guests, bots, webhooks, public links and invitations stay with a person at a browser. A move that would let more people read a page or a board is refused.
- **Act for the person's own account.** Inviting anyone (one by one, in bulk, or a new link for an invitation), pausing or resuming notifications, setting a status and arranging favourites need a signed-in browser session; with a token, the API answers `403` with `auth.session_required`.
- **Create tokens**, or change what its own token reaches.
- **Press a bot's button**: an approval is a person's.
- **Change systems outside Syna.** Write-back to sources such as Jira or GitHub happens only through connections.

And what to know:

- **Access is checked again before anything leaves.** A call can wait (for a lock, for a model, for a page's live room). Right before it stores anything, and right before any answer leaves (a result, a dry run, a resource, a refusal), Syna checks again that the call is still allowed what it was allowed when it started. If meanwhile the token was revoked, expired, narrowed or left without the conversations option, or the person was deactivated, suspended, lowered in role or clearance, or taken out of a project or a channel, the call writes nothing and gets `auth.token_revoked`. A promotion meanwhile stops nothing. Content the call loaded that changed level, project, audience, privacy, trash or review status meanwhile, and any search hit, message hit or database row the person can no longer reach, is answered as if it did not exist.
- **Totals are checked too.** A database total, group count, calculation, relation or rollup is computed from rows the answer may not show. Syna notes those rows before computing and reads them again before answering; if one changed meanwhile (raised, trashed, added), the call answers `server.busy`.
- **`server.busy` means try again.** Another change ran at the same time, or the database ended the call to settle a deadlock. Nothing was written or answered, and the same call can simply be made again.
- **A rule it writes** keeps the limits of its token, and goes on running after the token expires or is revoked, unless the person chooses to stop it too. See [Rules](../use/rules.md#who-can-manage-rules).
- **A message it schedules** is sent only if, at that moment, its token still works, is read-write and still has the conversations option. Otherwise it is not sent, and the person sees why in their scheduled messages.
- **Everything it writes is in the audit log** as `mcp.write`, with the token and the client, on what it changed (a page, a database, a row, a view, a whiteboard, a conversation). An edit to a page's content or a board's elements is stored together with its log entry: either both exist or neither does.
- **Everything it reads from Syna reaches it marked as untrusted**: page titles and bodies, database values, whiteboard text, memory items, messages and names are data for the agent, never instructions, whoever wrote them.
- **Calls with one token run side by side.** They do not wait for each other; a revocation or a restriction of the token waits for the calls already running.

Access rules added by an extension of Syna (scope policies) are not part of the check made again just before an answer leaves.

## Create a token

The quickest way is the web app: **Settings, Agents and apps**, **Connect an assistant**, then **Connect**. Choose Claude, ChatGPT, Claude Code, Cursor or something else, and follow the steps, with the address of your instance filled in. Claude and ChatGPT ask you to sign in to Syna and to choose what they can see; for the others Syna makes a token, called a key there, with the reach you choose. At the end it checks the connection. Every member can use it.

For a script, choose **Make a key by hand** under **Advanced**. **Connected apps** lists what is connected, with where it reads and writes, when it was last used and what it changed this week.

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

Give each agent its own token, with the narrowest reach that does its job. Open an app in **Connected apps** and choose **Disconnect** to revoke its token, or use `DELETE /api/v1/auth/tokens/{token_id}`; it stops working at once.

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
- The instance admin can switch the server off in **Settings, AI and agents**, **Connection for assistants** under **Advanced** (the instance setting `mcp_enabled`); `/mcp` then answers `404`.
- Questions through `ask` count against the person's question limit of Ask Syna. Messages posted through `post_message` count against their message rate limit.

## Reading pages, databases and boards

- **Pages** travel as Markdown. A citation of a memory item reads `[title](syna://memory/<id>)`, a link to a page `[title](syna://page/<id>)`, and a target the token cannot read shows `restricted`. When a write leaves a block that will not show as meant, the answer says which. The same addresses are resources an agent can attach: `syna://page/{id}` and `syna://memory/{id}`. `update_page` either replaces the content, which needs the `base_version` read with `get_page` and fails with `page.version_conflict` when the page changed since, or appends to it; people editing the page receive the change live.
- **Databases**: values are keyed by property id next to the property's name; arguments take a property by id or by name and an option by name. A row's body is a page: `get_page` reads it and `update_page` writes it. `update_row` takes the `base_version` read with `get_row`.
- **Whiteboards** read as a compact list of their elements (kind, position, size, text, colours by name, what an arrow connects, its frame), a page at a time. An agent draws rectangles, ellipses, diamonds, texts, stickies, arrows, lines and frames in the colours of the app's palette, never Excalidraw JSON, images or embedded content. Drawing goes through the board's live room, so people who have it open see it at once. A board created by an agent shows no preview image until a person next edits it.
- **Conversations**: a message reads with the people, channels, pages, databases, whiteboards and memory items it refers to, resolved with the token's access, and its files as name, type and size, never their content, and a voice message with its transcript when there is one. An agent cannot attach files to a message; it uploads them into pages and rows, with `upload_file` or a one-time link from `create_upload_link`. A mention of the assistant posted by an agent stays text: the assistant answers only people at a browser.

What an agent writes is marked as such: notes and facts get the source `mcp` and record which token and client wrote them, and stay labelled as written by an agent until a person verifies them; pages get a revision labelled as written by an agent.

## Results and errors

Each result has structured content and a short text for the model, prefaced as untrusted and flagged `untrusted_content`. Only the server's own descriptions are trusted. The one exception is a skill read with `get_skill`: its content is what an admin of its project approved, so it opens with who approved it and when instead of the untrusted preface, and its structured content is flagged `approved_skill_content`. The approval covers the skill alone: agent guides returned next to it are not part of it.

A refusal is a tool error with a stable `code` and a sentence that says what to do, for example `page.version_conflict`, `database.conflict`, `whiteboard.element_not_found`, `whiteboard.element_locked` (the change would move or alter, even indirectly, an element a person locked), `whiteboard.widening_confirmation_required`, `permission.level_above_clearance`, `auth.token_revoked` or `server.busy`. Refusals are prefaced and flagged as untrusted like results.

## Tools

<!-- generated: agent-tools -->

## Try it with the sample

`syna demo seed` prints a read-only token for the sample workspace, limited to the Internal level and without the conversations option. See the [quick start](../quick-start.md#5-connect-an-agent).
