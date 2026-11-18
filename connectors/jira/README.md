# Syna Jira connector

Imports issues and their comments from Jira Cloud projects (`https://<site>.atlassian.net`), keeps them up to date, and can create issues, add comments and move issues through their workflow from Syna. Jira Data Center and Server are not supported.

## API token

The connector signs in with the email of an Atlassian account and an API token of that account:

1. Sign in to https://id.atlassian.com/manage-profile/security/api-tokens with the account Syna should use. A dedicated account makes it clear in Jira what Syna changed.
2. Choose **Create API token** (not the variant with scopes), give it a name and an expiry date, and copy it.
3. Save the account email and the token in the connection. Renew the token before it expires.

The account needs these project permissions on every imported project:

- Browse projects: to import issues and comments.
- Create issues, Add comments, Transition issues: only to use the matching actions.

## What is imported

| Item    | Identifier                         | Notes                                                                                     |
| ------- | ---------------------------------- | ----------------------------------------------------------------------------------------- |
| Issue   | `<issue id>`                       | Title `KEY-12: summary`. Status, type, priority, assignee, labels, parent and sprint are kept. The reporter is the author. |
| Comment | `<issue id>#comment-<comment id>`  | Child of its issue.                                                                       |

Identifiers use the numeric ids of Jira, so moving an issue or renaming a project key changes nothing. Descriptions and comments are converted from the Atlassian document format to Markdown (headings, lists, code, links, mentions, tables).

Content Jira shows only to some people is handled according to the setting "Restricted content": issues with a security level and comments restricted to a role or a group, and the comments of such an issue.

- `skip` (default): this content is not imported. When an issue or a comment becomes restricted, it is removed from Syna.
- `import`: this content is imported and marked as restricted, so that Syna stores it at the highest confidentiality level of the workspace. When an item becomes restricted or stops being so, it is updated with the matching mark instead of being removed.

Changing the setting makes the next sync a full one, so it applies to content already read as well; while the connection is active that sync starts at once.

A sync reads the issues updated since the previous one, project by project, together with their comments, and saves its position after every page, so an interruption or a rate limit never restarts it from the beginning. A project the account can no longer read is reported without blocking the others. The "Import from" date bounds the first sync to what was updated on or after it.

## Real-time updates

A Jira administrator adds a webhook under Settings, System, WebHooks, Create a WebHook:

- URL: the address shown in the connection
- Secret: the webhook secret saved in the connection
- Events: Issue created, updated and deleted; Comment created, updated and deleted
- JQL filter (optional): `project in (DOCS, OPS)` with the keys of the connection

Every request is verified against its `X-Hub-Signature` signature and refused otherwise. A delivery already received (same `X-Atlassian-Webhook-Identifier`, which Jira keeps on retries) is ignored. Webhook payloads carry rich text in wiki markup, so the connector reads the issue or the comment again from the API before updating it.

## Deletions

Deleted issues and comments, and issues moved to a project outside the connection, are removed at once through the webhook. Without a webhook they are removed by the next full sync.

## Actions

- `create_issue`: project, summary, description, issue type (Task by default), labels.
- `add_comment`: issue key, body.
- `transition_issue`: issue key and the transition, by its name, the status it leads to, or its id. Transitions that ask for more fields must be done in Jira.

Text is sent as plain paragraphs. All actions only write to the projects of the connection.

## Tests

From the repository root:

```bash
uv run --package syna-connector-jira pytest connectors/jira
```
