---
title: Audit log
description: Read the append-only record of who changed what in a workspace, filter it, and know what it does and does not contain.
---

The audit log is the record of changes that matter: who joined, who got which role or clearance, which project became visible to whom, which connection was retargeted, which page was published. It is append-only. The database refuses updates and deletes of its rows, and the rows hold no references that would delete them with a user, a token or a workspace, so an event outlives all three.

Owners, admins and who has the duty [**Security and activity**](who-can-do-what.md#duties) read the log of their workspace in **Settings, Activity**: everything that changed who can see what, and who did it, as sentences, newest first and by day. It opens on the last 30 days. Filter it by **What happened** (people and access, projects, settings, or things done by an assistant), **Who did it** and **When** (today, yesterday or **Between these dates**), and choose **Show more** for the older entries. **Clear filters** goes back to the last 30 days. A refused attempt is marked **Refused**, and an action made with an access token says so. Nothing there can be edited or deleted. The route below is under `/api/v1`.

## What each admin sees

Being an admin does not open every entry. An entry is listed to an admin only if they could read what it is about, now:

- An entry about a conversation (a private channel, a direct conversation, a webhook of a channel) is listed only to an admin who can read that conversation at that moment: an admin who is not part of a private conversation does not see its events.
- An entry about a page, a database, a row, a whiteboard, an attachment or a memory item, or one that names any of them in its details (the rows of a bulk change, the sub-pages and boards a move took along or a level change raised, the page of a revision, what a comment was on), is listed only to an admin who can read every one of them now. A memory item counts as the memory reads it: its project, level and audience, and a fact still under review only for editors of its project.
- An entry about something deleted since is listed only to an admin who reads every level of every project.
- Who has the duty **Security and activity** is not in every project, as an admin is: entries that name a project they do not open are left out too.

So two admins with different clearances can see different logs. The pages of the log stay consistent while you read: an entry hidden from you meanwhile never breaks **Show more**. If the app was upgraded while the screen was open, the list simply starts again from the newest entry.

## Read the log

`GET /workspaces/{workspace_id}/audit` returns the events of the workspace, newest first.

| Parameter | Meaning |
| --- | --- |
| `action` | An exact action, such as `member.change_role`. |
| `actor` | The id of the user who did it. |
| `since` | Events at or after this time. A date and time with its time zone. |
| `until` | Events before this time. |
| `limit` | 1 to 200. The default is 50. |
| `cursor` | The `next_cursor` of the previous page, to get the older events. |

The answer has `items` and `next_cursor`. When `next_cursor` is null you reached the oldest event. The cursor is opaque: pass it back as it is. It stays valid when an entry is hidden from you between two pages; a cursor the server can no longer read (after an upgrade) is refused with `audit.invalid_cursor`, and you start again without one. For example, to see who changed roles in November:

```
GET /api/v1/workspaces/{workspace_id}/audit?action=member.change_role&since=2026-11-01T00:00:00Z&until=2026-12-01T00:00:00Z&limit=100
```

## What an event holds

| Field | Meaning |
| --- | --- |
| `id`, `occurred_at` | The identifier and the time. |
| `action` | What happened, written as `<thing>.<verb>`. |
| `outcome` | `success` or `failure`. A refused or failed attempt is recorded too. |
| `actor` | Who did it: user id, name, email, and the `token_id` when an access token was used. Null for system events. |
| `target_type`, `target_id` | What it happened to. |
| `metadata` | Small values that explain the change, such as `from` and `to`. |
| `ip` | The address the request came from. |

An event is written in the same transaction as the change, so it exists if and only if the change was committed.

The log never holds content or secrets. A page title, a message, a token, a key or a connection setting is not in it. A change of role says who and from what to what, but not what the person has written.

## What is recorded

Actions are grouped by what they concern. The list is not exhaustive: new features add their own events. Filter by an exact `action` to find them.

| Area | Actions |
| --- | --- |
| Workspace | `workspace.create`, `workspace.update`, `workspace.change_settings`, `workspace.change_models` |
| Members | `member.change_role`, `member.change_clearance`, `member.change_projects`, `member.change_status`, `member.change_end`, `member.end_stay` (the last day of a stay went by), `member.remove`, `member.change_access` (many people at once, through a group or an end date), `member.correct_access` (the nightly check found somebody whose saved access was not what they were given, and kept the narrower of the two) |
| Reports | `report.create`, `report.close`: the kind of thing and the reason, never the content or the note. Only who received the report sees them |
| Requests and reviews | `access_request.*` for who asks to open something and the answer, `access_review.schedule`, `access_review.start`, `access_review.finish` |
| Invitations | `invite.create`, `invite.accept`, `invite.regenerate`, `invite.revoke` |
| Projects | `project.create`, `project.rename`, `project.change_visibility`, `project.change_default_level`, `project.change_fact_review_mode`, `project_member.add`, `project_member.change_role`, `project_member.remove` |
| Levels | `level.create`, `level.update` |
| Access tokens | `token.create`, `token.revoke` of tokens tied to a workspace |
| Connections | `connection.create`, `connection.update`, `connection.retarget`, `connection.activate`, `connection.pause`, `connection.resume`, `connection.retry`, `connection.request_sync`, `connection.sync`, `connection.run_action`, `connection.accept_unrestricted`, `connection.keep_restricted`, `connection.delete`, `connection.purge` |
| Public links | `public_link.create`, `public_link.update`, `public_link.resume`, `public_link.suspend`, `public_link.revoke` |
| Pages and whiteboards | `page.create`, `page.rename`, `page.move`, `page.trash`, `page.restore`, `page.purge`, `page.change_level`, and the same verbs for `whiteboard`; `page.lock`, `page.unlock`; `synced_block.create`, `synced_block.update`, `synced_block.restore`, `synced_block.detach`; `workspace_gif.create`, `workspace_gif.delete`; `snippet.create`, `snippet.update`, `snippet.delete` for the snippets of the workspace; `page.share_with_person`, `page.change_person_access`, `page.stop_sharing_with_person` |
| Memory | `memory_item.raise_level`, `memory_item.lower_level`, `memory_item.change_audience`, `memory_item.trash`, `memory_item.restore`, `memory_item.purge`, `memory_item.verify`, `memory_report.create`, `memory_report.resolve` |
| Databases and files | `database.change_row_access` (who sees the rows), `database.change_people` (who opens the database), `database.follow_source`, `database.unfollow_source`, `database.export`, `database.import`, `attachment.create`, `attachment.trash`, `attachment.purge` |
| Rules | `automation_rule.*` events such as run and pause |
| Agents | `agent.create`, `agent.update`, `agent.enable`, `agent.disable`, `agent.pause`, `agent.delete`, `agent.run`, `agent.undo`, and `agent.write` for each change an agent makes, with the agent, its run and the person behind it |
| Conversations | `conversation.create`, `conversation.update`, `conversation.archive`, `conversation.unarchive`, `conversation.change_visibility`, `conversation.change_level`, `conversation.change_memory`, `conversation_member.add`, `conversation_member.change_role`, `conversation_member.remove`, `member.convert_guest`; `retention.change` (how long messages are kept), `retention.delete` (how many messages and files expired); `slack_import.*` for the history of Slack |
| Bots and webhooks | `bot.create`, `bot.update`, `bot.deactivate`, `bot.reactivate`, `bot_token.*`, `bot.events_*`; `webhook.create`, `webhook.update`, `webhook.pause`, `webhook.resume`, `webhook.rotate_secret`, `webhook.revoke` (on the channel, with `webhook_id`) |
| Agents | `mcp.write`: every write through the agent server, on what it changed, with the token and the client |
| Exports | `export.request`, `export.download` |

Changes that widen an audience carry the numbers that matter. A visibility change records how many people gained access, and a retarget records the audience before and after.

### Sign-ins and accounts are not in the workspace log

Events about a person's own account have no workspace, so they are not in the log you read. This covers sign-in and sign-out, password changes, two-step verification, sessions and identity providers. Instance admins read them in a separate log, `GET /instance/audit`, which holds only events without a workspace. Instance admins do not see what happens inside workspaces they do not belong to.

## Limits

- There is no export. Read the log through the route above and copy what you need.
- It records changes and the attempts to make them, not ordinary reading such as opening a page or searching. Editors see [who opened a page](../use/pages.md#see-who-opened-a-page) on the page itself.
- It does not record the edits made to the content of a page, which happen every few seconds while someone types.

For who can reach what right now, use **Who sees what**: see [People](people.md#see-who-can-access-what). The log tells you how it came to be that way.
