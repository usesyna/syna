# Syna Linear connector

Imports issues and their comments from Linear teams, keeps them up to date, and can create issues and add comments from Syna.

## API key

The connector signs in with a personal API key:

1. In Linear, open Settings, Account, Security & access, and create a personal API key under **Personal API keys**. A dedicated account makes it clear in Linear what Syna changed.
2. Give the key read access to the teams to import, and, only to use the matching actions, permission to create issues and comments. A key sees what the account that owns it sees: it has to be a member of every team to import, private ones included.
3. Save the key in the connection. Linear shows it once.

## What is imported

| Item    | Identifier             | Notes                                                                                                                                                      |
| ------- | ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Issue   | `<issue id>`           | Title `ENG-12: title`, description as written (Markdown). State, priority, assignee, project, cycle, parent issue, estimate, due date and labels are kept. The creator is the author. |
| Comment | `comment-<comment id>` | Child of its issue. A comment on a passage starts with that passage. Replies point to their parent comment in the metadata.                                 |

Identifiers use the ids of Linear, so moving an issue to another team or renaming a team key changes nothing. Each item links back to Linear, a comment to the comment itself.

Not imported: project documents and updates, initiatives, attachments, and comments that are not on an issue. They are scoped by project rather than by team, so they cannot follow the privacy of a team.

### Private teams

Issues of a private team, and of the teams inside it, are visible to its members only. They are handled according to the setting "Restricted content":

- `skip` (default): they are not imported. When a team becomes private, what was imported from it is removed.
- `import`: they are imported and marked as restricted, so that Syna stores them at the highest confidentiality level of the workspace. The comments of such an issue are restricted too.

The connector remembers how each team was imported. When a team turns private or public, or the setting changes, that team is read again from the start with the right mark; there is nothing to do by hand.

## How a sync works

Per team, a sync reads the issues changed since the previous one, then the comments changed since the previous one, because a comment does not always change its issue. Linear lists the newest first, so a sync in progress saves the page it reached, and only a sync that reaches the end moves the starting point forward. An interruption or a rate limit resumes from the saved page.

The next sync starts five minutes before the newest change the previous one saw; reading an issue twice does no harm. "Import from" bounds the first sync to what was updated on or after that date. Pages are small (50 issues, 100 comments) to stay well under the complexity limit of Linear (10,000 points a query). A key may make 2,500 requests an hour; when Linear asks to slow down the sync waits if it is short and otherwise resumes later on its own.

## Real-time updates

A Linear workspace administrator creates a webhook under Settings, API, Webhooks, New webhook:

- URL: the address shown in the connection
- Data change events: Issues and Comments
- Teams: all public teams, or the specific team (a private team needs a webhook of its own)

Save the signing secret Linear shows as the webhook secret of the connection.

Every request is verified against its `Linear-Signature` (the hex HMAC-SHA256 of the raw body) and refused otherwise. A request whose `webhookTimestamp` is more than a minute away from the clock of the server is refused as a possible replay, so the server clock has to be right. A delivery already received (same `Linear-Delivery`, which Linear keeps on retries) is ignored. Issue and Comment events of type create, update and remove are handled; the issue or comment is read again from the API, so a webhook and a sync produce the same item.

## Deletions

Archived and trashed issues and comments are noticed by the next incremental sync and removed, and so is an issue found to have moved to a team outside the connection. Issues and comments deleted for good are removed at once through the webhook; without a webhook, the next full sync removes them.

## Actions

- `create_issue`: team, title, optionally description (Markdown), assignee (the email of a member), labels (names of existing labels of the team or the workspace) and priority (`none`, `urgent`, `high`, `medium`, `low`).
- `add_comment`: issue identifier such as `ENG-12`, body (Markdown).

Both actions only write to the teams of the connection.

## Tests

From the repository root:

```bash
uv run --package syna-connector-linear pytest connectors/linear
```
