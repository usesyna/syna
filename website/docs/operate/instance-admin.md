---
title: Instance administration
nav: Instance admin
description: What the instance admin manages: accounts, identity providers, instance settings, usage, background jobs and the status page. The role gives no access to workspace content.
---

The instance admin is the operator of a Syna installation. The first account created on a fresh instance gets the role; others can be promoted from the web interface or with `syna admin promote <email>`. In the web app, instance administration is in **Settings**, under **Server** (or type **Instance admin** in the palette): **Accounts**, **Single sign-on**, **Colours and fonts**, **Status**, **Usage per workspace**, **Activity** and more. Every instance admin action needs a signed-in browser session: a token is never enough.

The role gives no access to any workspace's content. An instance admin reads a company's pages only as a member of that workspace, like anyone else.

## Accounts

The instance admin lists every account (`GET /api/v1/instance/users`) and can:

- **deactivate an account**, which ends its sessions, revokes all its tokens and pauses its personal connections;
- **reactivate** it;
- **grant or remove the instance admin role**. The instance always keeps at least one active instance admin;
- **turn off someone's two-step verification** when they lost their device. This needs the admin's own password, and a code when the admin uses two-step verification, and it ends that person's sessions. Nobody turns off their own this way.

There is no self sign-up: people join by invitation from a workspace admin or through [single sign-on](single-sign-on.md). Invitation links can always be copied and sent by hand; Syna also e-mails them when the operator has configured e-mail (see [E-mail and push notifications](install.md#e-mail-and-push-notifications)).

## Instance settings

| Setting | Values | Effect |
| --- | --- | --- |
| `workspace_creation` | `everyone` (default), `instance_admins` | Who may create company workspaces. |
| `mcp_enabled` | `true` (default), `false` | Turns the [agent server](../develop/agent-server.md) on or off for the whole instance. |
| `page_layout` | `stacked` (default), `panel`, `tabs` | Where the page of a database row shows its properties: **Above the text**, **In a side panel** or **In a tab**. In the app: **Colours and fonts**, **Pages of rows**. Workspaces, projects, databases and single pages can choose otherwise. |

Everything else is configured in the environment; see the [configuration reference](../reference/configuration.md). The instance admin can test the instance's default model of each slot with `POST /api/v1/instance/models/{slot}/test`.

## Usage

`GET /api/v1/instance/usage` totals model calls, tokens and estimated cost per workspace. Each workspace's admins see the detail by feature and by member. Calls to models without a known price are counted as unpriced.

## Status page

`GET /api/v1/instance/status` reports what an operator needs without reading logs:

- **Worker**: whether a worker is running and when each one last sent a heartbeat.
- **Queues**: jobs waiting, running and failed, per task.
- **Failed jobs**: the 50 most recent, with their error and attempts. A failed job can be retried.
- **Migrations**: the current and expected revision, and whether the database is up to date.
- **Storage**: attachments, bytes used, bytes in the trash, and free disk space.
- **Search index**: items waiting to be embedded, failed, embedded, above a workspace's ceiling, or without an embedding model.
- **Connections**: connections by state, those running, overdue, failed runs in the last 24 hours, webhook deliveries waiting, and connectors that cannot be loaded.

## Audit

Instance-level events, such as changes to accounts, identity providers and instance settings, are in `GET /api/v1/instance/audit`. Workspace events are in each workspace's [audit log](../admin/audit.md).
