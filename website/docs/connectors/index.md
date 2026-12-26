---
title: Connectors and connections
nav: Overview
description: How Syna imports content from other tools, what a connection is, how to choose where its content goes, and the fourteen connectors that ship with Syna.
---

A connector is a piece of Syna that knows how to read one kind of source, such as Jira or a Git repository. A connection is a connector configured for one source: its credentials, its settings, and the project and confidentiality level where what it imports will live. Syna reads the source, turns what it finds into items of the workspace, and keeps them up to date. Some connectors can also write back to the source, for example to create an issue or post a message.

This page covers what is common to every connection. Each connector has its own page with its credentials, settings, limits and webhook setup. Day to day administration (who can see which connections, how to change them, how to read their history) is in [Connections](../admin/connections.md).

## Shared and personal connections

A shared connection belongs to the workspace. Only workspace owners and admins create it. Use it for sources a team relies on, such as a Jira project or a documentation repository.

A personal connection belongs to one person. Editors can create one. It is private to its owner by default: what it imports is readable by the owner alone, whatever the project and level say. The owner can turn that off, and then the content follows the project and level like a shared one. A shared connection cannot be private. Gmail is the usual example of a personal connection.

## Choose the project and the level

Every connection targets one project and one confidentiality level. Everything it imports is stored there. If you do not choose, the connection uses the default project of the workspace and the level of that project. You must be able to edit the project and be cleared for the level you pick.

This choice matters more than any setting of the connector. Whoever can read that project at that level can read everything the connection imports, in search, in answers and through agents. A Slack channel, a transcript or a private repository does not stay as private as it was at the source unless the target is as narrow as the source. Before activating, ask who should read this content, and choose a project and a level limited to those people. See [projects and levels](../admin/projects-and-levels.md) and [access](../concepts/access.md).

An import never moves content. Items that already exist keep the project and level they were created with. If you change the target of a connection, the change applies to what is imported from then on.

## Set up a connection

A new connection starts as a draft. Nothing is imported until you activate it. The steps, with the route each one uses under `/api/v1`:

1. Create the connection (`POST /workspaces/{workspace_id}/connections`). The fields are `connector`, `name`, `scope` (`shared` or `personal`), `project_id`, `level_rank`, `private` (personal connections only), `sync_interval_minutes`, `config` and `secrets`. `GET /connectors` lists the installed connectors with the forms of their settings.
2. Check it (`POST /connections/{id}/check`). Syna uses the credentials with a few requests and says what is wrong, with a suggested fix.
3. Discover (`POST /connections/{id}/discover`). Syna lists what the credentials can import, such as repositories, channels, folders or teams, so you can choose from the list instead of typing.
4. Estimate (`POST /connections/{id}/estimate`). Syna gives a rough size and duration for the first import. Some connectors cannot estimate in advance and say so.
5. Preview the audience (`GET /connections/{id}/audience`). Syna counts the people who will be able to read what the connection imports, by role and by level, and how many of them can read the items the source marks as restricted. Pass `project_id`, `level_rank` or `private` to preview a target before saving it.
6. Activate (`POST /connections/{id}/activate`). Syna checks the connection once more and starts the first full sync.

Secrets (tokens, keys, signing secrets) are saved with the connection and are never returned by the API.

## Syncs

A connection that pulls from its source runs a sync on a schedule. The interval is `sync_interval_minutes`, from 5 to 10080 minutes (one week), and defaults to 60. After the first full sync, later syncs read only what changed. You can ask for a sync at any time (`POST /connections/{id}/sync`), and with `full` set it imports everything again and removes what the source no longer has. Changing the settings of a connection makes the next sync a full one.

Pausing a connection (`POST /connections/{id}/pause`) stops imports and keeps what was imported. Resuming it (`POST /connections/{id}/resume`) starts them again. The history of syncs is at `GET /connections/{id}/runs`, newest first, with how many items each run saw, created, updated, removed, skipped and could not store.

The Webhook connector never syncs: content arrives only when the sender pushes it. The Meeting transcripts connector syncs only for Fathom and Fireflies.

## Show a source as a database

What a connection imports can also be a [database](../use/databases.md#databases-that-follow-a-source): one row for each issue, file, event or other item, kept up to date with each sync, with columns of your own next to those of the source. Start a new database in the connection's project and choose **From a source**.

## Write back to the source

Connectors that can act in their source (create an issue, add a comment, post a message, save a draft) list their actions with `GET /connections/{id}/actions`, each with the shape of its input and output, and run one with `POST /connections/{id}/actions/{action}` and an `input`. Actions are available while the connection is active or in `error`, to the editors of its target project (for a personal connection, to its owner). Every attempt that reaches the source is recorded in the audit log as `connection.run_action`, failures included. Rules can call them too: see [Rules](../use/rules.md). Each connector page lists its actions.

## Health and errors

A connection is in one of these states:

| State | Meaning |
| --- | --- |
| `draft` | Setup is not finished. Check it, then activate it. |
| `active` | Importing on its schedule, or waiting for webhooks. |
| `paused` | Stopped by a person. Nothing is imported. |
| `error` | Stopped because something needs attention. |
| `disabled` | Being removed. |

The connection also carries one plain sentence that describes it: "Up to date", "Importing now", "Waiting for the first import", "Ready: changes arrive as the source sends them." (a connection that never syncs, such as Webhook), "Paused: nothing is imported.", "The last import failed: ... It is retried automatically", or "Stopped: ..." followed by what to do.

When a sync fails for a passing reason, such as the source being unreachable, Syna retries by itself. The wait grows with each failure, from 1 minute up to 6 hours. A source that asks Syna to slow down (rate limiting) is obeyed and never stops the connection; the sync keeps its progress and resumes later.

The connection stops in `error` in two cases: after 5 failures in a row, or at once when the error is one that retrying cannot fix, which means authentication, permission or configuration errors (an expired token, a missing scope, a repository that no longer exists). The sentence says what is wrong and what to do. Fix the cause, then retry (`POST /connections/{id}/retry`), which clears the error and starts again.

## Restricted content

Some sources keep part of their content visible to fewer people than the rest: a Jira issue with a security level, a Confluence page with view restrictions, a private Slack channel, a private team in Linear. Syna cannot give those items the audience they have at the source, so each connector offers a choice, usually named Restricted content:

- `skip` (the default for most): the restricted content is not imported, and is removed from Syna if it becomes restricted later.
- `import`: the content is imported and marked as restricted. Syna stores it at the highest confidentiality level of the workspace, so only people cleared for that level can read it, whatever the level of the connection is.

What counts as restricted differs by source, and each connector page says so. The GitHub connector names the choice Private repositories and the Git connector names it Visibility. Gmail, Meeting transcripts and Webhook never mark items as restricted, and their pages explain why.

When the source stops restricting an item, Syna does not lower it by itself. The item stays at the highest level and is listed for a person who manages the connection (`GET /connections/{id}/unrestricted`). That person either accepts it, which lowers it to the level of the connection and is recorded as a level lowering (`POST /connections/{id}/unrestricted/{item_id}/accept`), or keeps it at the highest level (`POST /connections/{id}/unrestricted/{item_id}/keep`).

## Real-time updates

Every connection has a webhook address, `POST /api/v1/hooks/{hook_id}` on your Syna address, shown with the connection. For connectors that support it, you add that address to the source (the connector page says where) together with a secret saved in the connection. Syna then imports changes within seconds instead of waiting for the next sync. Connections that do not receive webhooks still sync on their schedule.

The connector verifies every request with its own signature or secret and refuses the ones that fail. Most sources name each delivery, so that a retry is answered as a duplicate and ignored; where the delivery name is optional (Webhook, Meeting transcripts), the content of the request keeps a retry from creating a second item. The body can be up to 16 MiB. The answers are:

| Status | Meaning |
| --- | --- |
| 202 | Accepted. The work happens in the background. |
| 400 | The body is not JSON, or a header the source always sends is missing. |
| 200 | Duplicate. This delivery was already received. |
| 401 | The request is not authenticated. |
| 404 | No active connection with that address, or its connector takes no webhooks. |
| 413 | The request is too large. |
| 422 | The request is authenticated but cannot be turned into content. |
| 500 | The request could not be processed. |

The address only answers for connections in the `active` or `error` state. The last 50 deliveries of a connection, with their status only (never their content), are at `GET /connections/{id}/deliveries`.

## Sources on a private network

By default a connection reaches only public addresses over https. To import from a server on your own network, such as a Git server or GitHub Enterprise Server, the person who runs Syna lists it in `SYNA_CONNECTOR_ALLOWED_HOSTS`, a comma separated list of server names and address ranges, for example `git.internal,10.20.0.0/16`. Plain http is accepted only for those hosts, and not by every connector: the Git connector always requires https. See [configuration](../reference/configuration.md).

## Removing a connection

Removing a connection asks what to do with its items (`DELETE /connections/{id}?items=keep|purge`):

- `keep` removes the connection and leaves everything it imported where it is, with its level and audience. The items stay readable, but they are no longer updated.
- `purge` disables the connection at once and removes it together with everything it imported. This runs in the background.

A connection cannot be removed while a sync is running. Pause it first.

## The connectors

| Connector | Imports | Writes back | Real-time |
| --- | --- | --- | --- |
| [GitHub](github.md) | Issues, pull requests, comments, documentation, releases, optionally source files | Yes: create issues, add comments | Yes |
| [Git repository](git.md) | Documentation and chosen source files of any Git host | No | Yes (pushes) |
| [Jira](jira.md) | Issues and comments of Jira Cloud | Yes: create issues, add comments, move issues | Yes |
| [Confluence](confluence.md) | Pages, blog posts and comments of Confluence Cloud | Yes: create pages, add comments | Yes |
| [Linear](linear.md) | Issues and comments | Yes: create issues, add comments | Yes |
| [YouTrack](youtrack.md) | Issues and comments | Yes: create issues, add comments | No |
| [Slack](slack.md) | Threads and days of the channels you choose | Yes: post messages | Yes |
| [Google Drive](google-drive.md) | Docs, Sheets, Slides, text files, PDF and Word files, and other Office files by name | No | No |
| [Google Calendar](google-calendar.md) | Events of Google calendars, with attendees and links, for meeting prep | No | No |
| [Gmail](gmail.md) | Conversations you label for Syna | Yes: save a draft reply (never sends) | No |
| [IMAP mail](imap.md) | Conversations from the folders you choose | No | No |
| [E-mail capture address](email.md) | Mail sent to a private address of the workspace | No | Push only |
| [Meeting transcripts](transcripts.md) | Meetings from Fathom, Fireflies or any tool | No | Yes |
| [Webhook](webhook.md) | Any JSON a system pushes | No | Push only |

## Other ways in

Content can also be sent to Syna without a connector. The ingest API takes items from your own scripts and tools: see [the API](../develop/api.md). Files you have are imported by uploading them: see [capture and import](../use/capture-and-import.md). To read a source that none of the fourteen connectors covers, you can write your own: see [writing a connector](../develop/connectors.md).
