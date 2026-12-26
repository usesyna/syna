---
title: Connections
description: Connect a source, choose who can read what it imports, keep it healthy, and handle restricted content, retargeting and removal.
---

A connection is a connector configured for one source. This page is the administrator's view: who can create and manage connections, how to connect a source safely, how to keep connections healthy, and how to change or remove them. How connections and connectors work in general, with the full setup sequence, is in [connectors and connections](../connectors/index.md). Each source has its own page there, with its credentials and limits.

In the app, sources live in their projects. Each project has a **Sources** tab, after **Automations**, that lists that project's sources with their health; **All projects** has the same tab with every source you may see, each with its project. The tab shows when you can see one of the sources or may connect one there. A small red dot after the project's name in the sidebar, and on the tab, means one of its sources is failing or stopped. Addresses of sources from before, such as links in old messages, still lead to the source under its project.

![The Sources tab of the Engineering project: the paused Dispatch repository connection, and Connect a source in the top bar](/assets/screens/project-sources.png)

**Connect a source**, at the top of the tab, opens a guided setup in steps (**Basics**, **Connect**, **Choose**, **Review and start**) that runs the same checks as the routes below, including the audience preview, before the first import. All routes are under `/api/v1`.

## Who can do what

| | Shared connection | Personal connection |
| --- | --- | --- |
| Created by | Owners and admins. | Editors, unless [the workspace says otherwise](who-can-do-what.md#what-each-person-can-do). |
| Who reads what it imports | Whoever reads the target project at the target level. | The owner alone by default. The owner can turn that off. |
| Who manages it | Owners and admins. | Its owner. |
| Who sees it | Admins, and editors of the target project. | Its owner. |

You manage a shared connection only when you reach its project and your clearance covers its level. Otherwise Syna answers as if it did not exist. Personal connections of other people are never listed to you: you see only how many exist in each state.

## Connect a source

1. Decide who should read this content, then pick the project and the level that match. This is the most important step. Everyone who can read that project at that level can read everything the connection imports, in search, answers and agents. See [projects and levels](projects-and-levels.md).
2. Create the connection as a draft with `POST /workspaces/{workspace_id}/connections`. You must edit the target project and your clearance must cover the level. Without a choice, it uses the default project of the workspace and the level of the project. A sync interval is between 5 and 10080 minutes and defaults to 60.
3. Check it (`POST /connections/{id}/check`), pick what to import from the list the credentials can see (`POST /connections/{id}/discover`) and read the size estimate (`POST /connections/{id}/estimate`). Each says in plain words what is wrong and what to do.
4. Preview the audience (`GET /connections/{id}/audience`). It says how many people will be able to read what the connection imports, by role and by level, and how many of them can read restricted items. If the number surprises you, change the target before going on.
5. Activate it (`POST /connections/{id}/activate`). Syna checks once more and starts the first import, which is a full one.

Until you activate it, nothing is imported and its webhook address refuses requests.

## Change where content goes

Change `project_id`, `level_rank` or `private` with `PATCH /connections/{id}`. The new target applies to what is imported from then on. Items already imported keep the project and level they have: an import never moves content.

Moving a connection to a broader audience is a widening, so preview it first: pass the new `project_id`, `level_rank` or `private` to `GET /connections/{id}/audience` and read who would be able to read what comes next. Syna records the change as `connection.retarget`, with the size of the audience before and after and how many people gained access. A sync that is running stops, and a new one continues with the new target.

You can only choose a project you can edit and a level within your clearance. Only a personal connection can be private.

Changing the settings of a connection makes the next sync a full one. Secrets are written but never read back: a `PATCH` with `secrets` sets a field, and a null clears it.

## Keep connections healthy

`GET /workspaces/{workspace_id}/connections/overview` is the page to check first. It gives the number of shared connections in each state, the count of personal connections in each state, how many runs failed in the last 24 hours, and the list of shared connections that need attention: those stopped in `error`, and those that are active but failing.

Each connection carries a health block:

| Field | Meaning |
| --- | --- |
| `sentence` | The state in plain words, such as "Up to date", "Importing now" or "Stopped: ..." with what to do. |
| `last_success_at`, `next_sync_at` | When the last import worked and when the next one starts. |
| `consecutive_failures` | How many imports in a row failed. |
| `problem` | The last error, with a stable `code`, a `message` and a `fix`, until a run succeeds. |
| `item_count` | How many items the connection imported that you can read. |

### Act on a connection

| To | Use |
| --- | --- |
| Import now | `POST /connections/{id}/sync` |
| Import everything again and remove what the source no longer has | The same, with `full: true` |
| Stop imports, keeping what was imported | `POST /connections/{id}/pause` |
| Start again | `POST /connections/{id}/resume` |
| Try again after fixing the cause of an error | `POST /connections/{id}/retry` |
| See the history of syncs | `GET /connections/{id}/runs` |
| See recent webhook requests | `GET /connections/{id}/deliveries` |

A run records how many items it saw, created, updated, removed, skipped and failed to store, with the first few items that failed. A delivery shows its status only, never its content. Deliveries are kept for 14 days (which is also how long a replayed delivery is recognised) and the list shows the latest 50; at most 20 rejected deliveries an hour are recorded per connection, so a flood of bad requests is only partly listed. Runs are kept for 90 days.

Syna retries on its own when a failure is passing, and stops the connection in `error` when someone must act: invalid credentials, a lost permission, a wrong setting, a missing connector, or after five failures in a row. The message says what to fix. Read [health and errors](../connectors/index.md#health-and-errors) for the details, including how long Syna waits between attempts.

Some connectors receive changes through a webhook instead of, or as well as, syncing. The address is in the connection (`webhook_url`) and the connector's page explains where to paste it.

## Restricted content

Many sources keep some items visible to fewer people than the rest. Syna cannot copy that audience, so each connector offers to skip such items, which is the default for most, or to import them. Imported ones are stored at the highest level of the workspace, so only people cleared for that level read them, whatever the level of the connection is.

When the source stops restricting an item, Syna does not lower it by itself. The item stays at the highest level and is listed for you at `GET /connections/{id}/unrestricted`, with its title, address and the date it was lifted. You read only the items you can read yourself. For each one:

- Accept it with `POST /connections/{id}/unrestricted/{item_id}/accept`. The item drops to the level of the connection and the change is audited as a level lowering.
- Keep it with `POST /connections/{id}/unrestricted/{item_id}/keep`. It stays at the highest level, and the flag clears until the source restricts it again.

Both are recorded in the audit log as `connection.accept_unrestricted` and `connection.keep_restricted`.

## Personal connections and the people who own them

A personal connection acts with the permissions of its owner. When the owner can no longer feed it, Syna pauses it with a message saying why, and it cannot be resumed until the cause is gone. This happens when the owner:

- is deactivated by an instance admin, removed from the workspace, or suspended,
- is no longer an editor of the target project,
- has a clearance below the level of the connection,
- or has not turned on two-step verification in a workspace that now requires it. See [two-step verification](two-step.md).

When you suspend or remove a person, expect their personal connections to pause. What they imported stays where it is.

## Write back to the source

Some connectors can act in the source, for example create an issue or add a comment. `GET /connections/{id}/actions` lists the actions of a connection with the shape of their input. Editors of the target project run them with `POST /connections/{id}/actions/{action}`, within what they can read. An action that changes an existing object, such as commenting on an issue, works only for someone who can read the imported copy of that object. Every attempt is audited as `connection.run_action`, failures included.

## Remove a connection

`DELETE /connections/{id}` asks what to do with the content, through `items`:

- `keep` removes the connection and leaves everything it imported where it is, with its level and audience. It is no longer updated.
- `purge` disables the connection at once and removes it with everything it imported, in the background.

A connection cannot be removed while a sync is running. Pause it first. Removal is audited as `connection.delete`.

## What is recorded

Connection changes are audited without their settings or secrets: `connection.create`, `connection.update`, `connection.retarget`, `connection.activate`, `connection.pause`, `connection.resume`, `connection.retry`, `connection.request_sync`, `connection.delete`, `connection.run_action`, and the two restricted-content actions above. Syncs and purges record their own events. See [the audit log](audit.md).

If you need a source that Syna does not cover, [write a connector](../develop/connectors.md).
