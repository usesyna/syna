---
title: Linear connector
nav: Linear
description: Import issues and comments from Linear teams, and create issues and add comments from Syna.
---

The Linear connector imports issues and their comments from Linear teams, keeps them up to date, and can create issues and add comments from Syna. For the setup steps and rules shared by all connections, see the [overview](index.md).

## What it needs

The connector signs in with a personal API key:

1. In Linear, open Settings, Account, Security & access, and create a personal API key under Personal API keys. A dedicated account makes it clear in Linear what Syna changed.
2. Give the key read access to the teams to import and, only to use the matching actions, permission to create issues and comments. A key sees what the account that owns it sees, so the account has to be a member of every team to import, private ones included.
3. Save the key (`api_key`) in the connection. Linear shows it once.

For real-time updates, save the signing secret Linear shows when you create the webhook as the webhook secret (`webhook_secret`).

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Teams (`teams`) | none | Keys of the teams to import, for example `ENG` (the prefix of its issues). |
| Comments (`comments`) | on | Import the comments of the imported issues. |
| Import from (`start_date`) | empty | Import only issues updated on or after this date. Empty imports the whole history. |
| Restricted content (`restricted_content`) | `skip` | `skip` or `import`, for the issues of private teams and their comments. See below. |

## What is imported

| Item | Identifier | Notes |
| --- | --- | --- |
| Issue | `<issue id>` | Title `ENG-12: title`, description as written (Markdown). State, priority, assignee, project, cycle, parent issue, estimate, due date and labels are kept. The creator is the author. |
| Comment | `comment-<comment id>` | Child of its issue. A comment on a passage starts with that passage. Replies point to their parent comment in the metadata. |

Identifiers use the ids of Linear, so moving an issue to another team or renaming a team key changes nothing. Each item links back to Linear, and a comment to the comment itself.

Not imported: project documents and updates, initiatives, attachments, and comments that are not on an issue. They are scoped by project rather than by team, so they cannot follow the privacy of a team.

## Restricted content

Issues of a private team, and of the teams inside it, are visible to its members only. The setting Restricted content decides what Syna does with them:

- `skip` (default): they are not imported. When a team becomes private, what was imported from it is removed.
- `import`: they are imported and marked as restricted, so Syna stores them at the highest confidentiality level of the workspace. The comments of such an issue are restricted too.

The connector remembers how each team was imported. When a team turns private or public, or the setting changes, that team is read again from the start with the right mark. There is nothing to do by hand. An item that stops being restricted stays at the highest level until a person accepts or keeps it (see [restricted content](index.md#restricted-content)).

## How syncs work

Per team, a sync reads the issues changed since the previous one, then the comments changed since the previous one, because a comment does not always change its issue. Linear lists the newest first, so a sync in progress saves the page it reached, and only a sync that reaches the end moves the starting point forward. An interruption or a rate limit resumes from the saved page.

The next sync starts five minutes before the newest change the previous one saw. Reading an issue twice does no harm. Import from bounds the first sync to what was updated on or after that date.

Pages are small (50 issues, 100 comments) to stay well under the complexity limit of Linear (10,000 points a query). A key may make 2,500 requests an hour. When Linear asks to slow down, the sync waits if the wait is short and otherwise resumes later on its own.

## Real-time updates

A Linear workspace administrator creates a webhook under Settings, API, Webhooks, New webhook:

| Field | Value |
| --- | --- |
| URL | The address shown in the connection |
| Data change events | Issues and Comments |
| Teams | All public teams, or the specific team. A private team needs a webhook of its own. |

Save the signing secret Linear shows as the webhook secret of the connection.

Every request is verified against its `Linear-Signature` (the hex HMAC-SHA256 of the raw body) and refused otherwise. A request whose `webhookTimestamp` is more than a minute away from the clock of the server is refused as a possible replay, so the server clock has to be right. A delivery already received is ignored, using `Linear-Delivery`, which Linear keeps on retries. Issue and Comment events of type create, update and remove are handled. The issue or comment is read again from the API, so a webhook and a sync produce the same item.

## Deletions

Archived and trashed issues and comments are noticed by the next incremental sync and removed, and so is an issue found to have moved to a team outside the connection. Issues and comments deleted for good are removed at once through the webhook. Without a webhook, the next full sync removes them.

## Actions

| Action | Input |
| --- | --- |
| `create_issue` | `team`, `title`, and optionally `description` (Markdown), `assignee` (the email of a member), `labels` (names of existing labels of the team or the workspace) and `priority` (`none`, `urgent`, `high`, `medium`, `low`). |
| `add_comment` | `issue` (an identifier such as `ENG-12`), `body` (Markdown). |

Both actions write only to the teams of the connection.

## Limits

- A key makes at most 2,500 requests an hour.
- Pages of 50 issues and 100 comments keep each query under the Linear complexity limit of 10,000 points.
- The key sees only the teams its account belongs to.
- Project documents, initiatives and attachments are not imported.
