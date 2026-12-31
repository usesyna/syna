---
title: Jira connector
nav: Jira
description: Import issues and comments from Jira Cloud projects, and create issues, add comments and move issues through their workflow from Syna.
---

The Jira connector imports issues and their comments from Jira Cloud projects (`https://<site>.atlassian.net`), keeps them up to date, and can create issues, add comments and move issues through their workflow from Syna. It works with Jira Cloud only. To bring in a whole Jira Data Center or Server, once, see [Move from Confluence and Jira Data Center](../admin/atlassian-data-center.md). For the setup steps and rules shared by all connections, see the [overview](index.md).

## What it needs

The connector signs in with the email of an Atlassian account and an API token of that account:

1. Sign in to `https://id.atlassian.com/manage-profile/security/api-tokens` with the account Syna should use. A dedicated account makes it clear in Jira what Syna changed.
2. Choose Create API token (not the variant with scopes), give it a name and an expiry date, and copy it.
3. Save the account email (`email`) and the token (`api_token`) in the connection. Renew the token before it expires.

The account needs these project permissions on every imported project:

- Browse projects: to import issues and comments.
- Create issues, Add comments, Transition issues: only to use the matching actions.

For real-time updates, the secrets also take a webhook secret (`webhook_secret`).

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Jira site (`site_url`) | required | Address of your Jira Cloud site, for example `https://acme.atlassian.net`. |
| Projects (`projects`) | none | Keys of the projects to import, for example `DOCS`. |
| Import from (`start_date`) | empty | Import only issues updated on or after this date. Empty imports the whole history. |
| Comments (`comments`) | on | Import the comments of the imported issues. |
| Restricted content (`restricted_content`) | `skip` | `skip` or `import`, for issues with a security level and comments limited to a role or a group. See below. |

## What is imported

| Item | Identifier | Notes |
| --- | --- | --- |
| Issue | `<issue id>` | Title `KEY-12: summary`. Status, type, priority, assignee, labels, parent and sprint are kept. The reporter is the author. |
| Comment | `<issue id>#comment-<comment id>` | Child of its issue. |

Identifiers use the numeric ids of Jira, so moving an issue or renaming a project key changes nothing. Descriptions and comments are converted from the Atlassian document format to Markdown (headings, lists, code, links, mentions, tables).

## Restricted content

Jira shows some content only to some people: issues with a security level, comments restricted to a role or a group, and the comments of such an issue. The setting Restricted content decides what Syna does with them:

- `skip` (default): this content is not imported. When an issue or a comment becomes restricted, it is removed from Syna.
- `import`: this content is imported and marked as restricted, so Syna stores it at the highest confidentiality level of the workspace. When an item becomes restricted it is raised to that level. When it stops being restricted, it stays at that level until a person accepts or keeps it (see [restricted content](index.md#restricted-content)).

Changing the setting makes the next sync a full one, which applies the new choice to content already read.

## How syncs work

A sync reads the issues updated since the previous one, project by project, together with their comments, and saves its position after every page, so an interruption or a rate limit never restarts it from the beginning. A project the account can no longer read is reported without blocking the others. The Import from date bounds the first sync to what was updated on or after it.

## Real-time updates

A Jira administrator adds a webhook under Settings, System, WebHooks, Create a WebHook:

| Field | Value |
| --- | --- |
| URL | The address shown in the connection |
| Secret | The webhook secret saved in the connection |
| Events | Issue created, updated and deleted. Comment created, updated and deleted. |
| JQL filter (optional) | `project in (DOCS, OPS)`, with the keys of the connection |

Every request is verified against its `X-Hub-Signature` signature and refused otherwise. A delivery already received is ignored, using `X-Atlassian-Webhook-Identifier`, which Jira keeps on retries. A request without that header is refused. Webhook payloads carry rich text in wiki markup, so the connector reads the issue or the comment again from the API before updating it.

## Deletions

Deleted issues and comments, and issues moved to a project outside the connection, are removed at once through the webhook. Without a webhook they are removed by the next full sync.

## Actions

| Action | Input |
| --- | --- |
| `create_issue` | `project`, `summary`, `description`, `issue_type` (Task by default), `labels`. |
| `add_comment` | `issue` (the key, such as `DOCS-12`), `body`. |
| `transition_issue` | `issue` and `transition`, given by its name, the status it leads to, or its id. |

Transitions that ask for more fields must be done in Jira. Text is sent as plain paragraphs. All actions write only to the projects of the connection.

## Limits

- Jira Cloud only: addresses must look like `https://<site>.atlassian.net`.
- Only what the account can browse is imported.
- Actions send plain text, without formatting.
