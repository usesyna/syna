---
title: Instance administration
nav: Instance admin
description: What the instance admin manages: accounts, identity providers, instance settings, usage, background jobs and the status page. The role gives no access to workspace content.
---

The instance admin is the operator of a Syna installation. The first account created on a fresh instance gets the role; others can be promoted from the web interface or with `syna admin promote <email>`. In the web app, instance administration is in **Settings**, under **Administration** (or type **Instance admin** in the palette):

- **Accounts and sign-in**: the accounts, and [single sign-on](single-sign-on.md);
- **AI and agents**: whether Ask Syna may propose changes, the instructions every assistant reads, the reports assistants send, and the [agent server](../develop/agent-server.md);
- **Appearance**: the colours and the font of the whole server, in the app and in the e-mails it sends;
- **Sources and workspaces**: the sources of the server, what no rule could sort, and deleted workspaces;
- **Status and usage**: jobs, database, disk space, what AI costs, and the server log.

Every instance admin action needs a signed-in browser session: a token is never enough.

The role gives no access to any workspace's content. An instance admin reads a company's pages only as a member of that workspace, like anyone else.

## Accounts

In **Accounts and sign-in**, **Accounts**, the instance admin opens the line of a person. The list is also at `GET /api/v1/instance/users`. There they can:

- **Block access**, which deactivates the account: ends its sessions, revokes all its tokens and pauses its personal connections;
- **Unblock** it;
- **Let them run the server**, which grants the instance admin role, or **They no longer run the server**, which removes it. The instance always keeps at least one active instance admin;
- **Lost their phone**, which turns off their two-step verification. This needs the admin's own password, and a code when the admin uses two-step verification, and it ends that person's sessions. Nobody turns off their own this way.

There is no self sign-up: people join by invitation from a workspace admin or through [single sign-on](single-sign-on.md). Invitation links can always be copied and sent by hand; Syna also e-mails them when the operator has configured e-mail (see [E-mail and push notifications](install.md#e-mail-and-push-notifications)).

## Instance settings

| Setting | Values | Effect |
| --- | --- | --- |
| `workspace_creation` | `everyone` (default), `instance_admins` | Who may create company workspaces. |
| `mcp_enabled` | `true` (default), `false` | Turns the [agent server](../develop/agent-server.md) on or off for the whole instance. In the app: **AI and agents**, **Connection for assistants** under **Advanced**. |
| `page_layout` | `stacked` (default), `panel`, `tabs` | Where the page of a database row shows its properties: **Above the text**, **In a side panel** or **In a separate tab**. In the app: **Appearance**, **Where the fields of a row go** under **Advanced**. Workspaces, projects, databases and single pages can choose otherwise. |
| `app_enabled` | `true` (default), `false` | Whether people can use the Syna app for phones and tablets with this server, as **The Syna app** in **Accounts and sign-in**. Off, no device can sign in and those already signed in stop at once; turned on again, they go on without signing in. The website does not change. |
| `app_offline_enabled` | `true` (default), `false` | Whether the app may keep what people opened, encrypted on their devices, to read it again without a network, as **Reading in the app without a network** in **Accounts and sign-in**. Off, the devices erase what they kept as soon as they reach the server. See [Reading offline in the app](security.md#reading-offline-in-the-app). |
| `push_enabled` | empty (default), `true`, `false` | Whether people can receive notifications in their browser and in the app, as **Notifications on devices** in **Accounts and sign-in**. Empty, they can only when the configuration has the push keys. Turned on without keys there, Syna makes a pair and keeps it encrypted. Off, nothing is sent, and devices already subscribed start again when it is turned on. |
| `app_push_enabled` | `true`, `false` (default) | Whether that includes the Syna app, through the relay of `SYNA_PUSH_RELAY_URL`. While it is off the app says that notifications are not available yet, and nothing reaches the relay. |

Everything else is configured in the environment; see the [configuration reference](../reference/configuration.md). The instance admin can test the instance's default model of each slot with `POST /api/v1/instance/models/{slot}/test`.

## Usage

`GET /api/v1/instance/usage` totals model calls, tokens and estimated cost per workspace. In the app it is **Status and usage**, **What AI costs**. Each workspace's admins see the detail by feature and by member. Calls to models without a known price are counted as unpriced.

## Status page

`GET /api/v1/instance/status` reports what an operator needs without reading logs, and **Settings, Status and usage** shows it:

- **Worker**: whether a worker is running and when each one last sent a heartbeat.
- **Queues**: jobs waiting, running and failed, per task.
- **Failed jobs**: the 50 most recent, with their error and attempts. A failed job can be retried.
- **Migrations**: the current and expected revision, and whether the database is up to date.
- **Storage**: attachments, bytes used, bytes in the trash, and free disk space.
- **Search index**: items waiting to be embedded, failed, embedded, above a workspace's ceiling, or without an embedding model.
- **Connections**: connections by state, those running, overdue, failed runs in the last 24 hours, webhook deliveries waiting, and connectors that cannot be loaded.

## Audit

Instance-level events, such as changes to accounts, identity providers and instance settings, are in **Status and usage**, **Server log** under **Advanced**, and in `GET /api/v1/instance/audit`. Workspace events are in each workspace's [audit log](../admin/audit.md).
