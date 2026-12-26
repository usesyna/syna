---
title: Slack connector
nav: Slack
description: Import the conversations of chosen channels of an external Slack workspace as readable threads and days, and post messages back.
---

The Slack connector imports the conversations of the channels you choose in a Slack workspace, keeps them up to date, and can post messages back. It reads a Slack workspace that your company already uses. Direct messages and group direct messages are never imported. Private channels are left out unless you decide otherwise (see "Restricted content"). For the setup steps and rules shared by all connections, see the [overview](index.md). To move the whole history of Slack into the conversations of Syna, use the [import of an export](../admin/slack-history.md).

Everything the connection imports is readable by whoever can read its project and level in Syna, which may be more people than the Slack channel had. Choose the target with that in mind.

## What it needs

Slack only lets an app read what its workspace gave it, so you create a small app of your own. Create it inside your workspace and do not distribute it: apps distributed publicly face much tighter limits on how often they can read history.

1. Go to `https://api.slack.com/apps` and choose Create New App, From scratch. Name it (for example "Syna") and pick the workspace.
2. Under OAuth & Permissions, Bot Token Scopes, add:
   - `channels:read` and `channels:history`: list and read public channels.
   - `users:read`: show people by name instead of by identifier.
   - `groups:read` and `groups:history`: only to import private channels.
   - `chat:write`: only to post messages from Syna.
3. Choose Install to Workspace. Copy the Bot User OAuth Token. It starts with `xoxb-`.
4. Add the app to every channel to import: open the channel in Slack, type `/invite`, then choose the app. The app only reads channels it belongs to.
5. Save the token (`bot_token`) in the connection. The connection check lists the exact scopes that are still missing, if any.

When you add a scope later, choose Reinstall to Workspace and save the new token.

The bot token must start with `xoxb-`. A user token (`xoxp-`) or an app token (`xapp-`) is refused. For real-time updates, the secrets also take the signing secret (`signing_secret`).

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Channels (`channels`) | none | The channels to import, chosen from the list the app can see (name, members, public or private). They are stored as channel ids such as `C0123456789`. Typed names are refused. |
| Private channels (`restricted_content`) | `skip` | `skip` or `import`, for private channels. See "Restricted content". |
| Import from (`start_date`) | empty | Import only conversations from this day on. Empty means the whole history of each channel. |

## What is imported

The unit is the conversation and not the single message, so that a person who lands on an item from an answer finds a whole conversation they can read without opening Slack.

| Item | Identifier | Content |
| --- | --- | --- |
| Thread | `<channel id>:thread:<first ts>` | The first message and all its replies, in order. Titled `#channel: <first line>`. |
| Day of a channel | `<channel id>:day:<YYYY-MM-DD>` | The top-level messages of one day that have no replies. Titled `#channel on <date>`. |

Threads are single items, however long, because replies make no sense without their first message. Messages without replies are too short to be useful alone, so they are grouped per channel and per day. A message that gets its first reply moves from its day to a new thread. Days are UTC days, and the times in the text are UTC.

In the text of an item:

- People are shown by their display name (`@Ada`), channels as `#name`, links as Markdown links, `*bold*` and `~strike~` as Markdown, and code is kept as written.
- Emoji become characters: the shortcode for the party popper becomes that character, and a shortcode Syna does not know is written in words, for example `(party parrot)`.
- Each message starts with its author and its time. The time is a link to the message in Slack, so every message has a permalink. The item itself links to its first message.
- Files are listed by name with their link in Slack and never downloaded. The text of link previews and of messages posted by apps is kept as a quotation.
- Joins, topic changes and other system notices are left out.

Each item belongs to its channel (`parent_external_id` is the channel id), which is how Syna removes everything of a channel in one step. The metadata holds the kind (`thread` or `day`), the channel name and id, whether it is private, the number of messages and the participants.

## Restricted content

Slack restricts by channel. The setting Private channels decides what Syna does with private ones:

- `skip` (default): private channels are not imported. If a channel that was imported becomes private, everything imported from it is removed from Syna.
- `import`: private channels are imported and every item is marked as restricted, so Syna stores it at the highest confidentiality level of the workspace and only people allowed to see that level can read it. The app must be a member of the private channel, and needs `groups:read` and `groups:history`.

Removing a channel from the connection also removes what was imported from it.

## How syncs work

The first sync reads each channel from its creation (or from Import from) in stretches of thirty days and saves its position after each one, so an interruption or a rate limit never restarts it from the beginning. Slack allows only a handful of reads per minute, so a very large workspace takes a while on the first run.

Later syncs read again the last seven days of each channel, because Slack gives no list of what changed. This picks up edits and deletions of messages, and new or removed replies to threads of the last seven days. To save requests, a thread is read again only when its replies or its first message changed. A day whose messages were all deleted is removed.

Reading by schedule has limits, which the webhook closes:

- A reply added to, or edited in, a thread older than seven days is not noticed, and neither is an edit of a reply in a recent thread.
- A thread or a day deleted more than seven days ago stays until the next full sync, which removes whatever is no longer in Slack.

A channel that is renamed is read again from the start at the next sync, because titles carry the name. A channel the app can no longer read is reported with the others still synchronized.

## Real-time updates

Real-time updates are optional. With the signing secret saved, Slack pushes changes as they happen:

1. In your Slack app open Event Subscriptions and turn them on.
2. Set the Request URL to the address shown in the connection. Slack checks it by sending a `url_verification` request carrying a `challenge` value, which the address must send back as the body of its answer. The connector authenticates that request and returns the value to echo.
3. Under Subscribe to bot events add `message.channels` (and `message.groups` for private channels) and `channel_deleted` (and `group_deleted`). Do not add `message.im` or `message.mpim`.
4. Save the Signing Secret (Basic Information) in the connection.

Every request is checked against its `X-Slack-Signature` (HMAC-SHA256 of `v0:<timestamp>:<body>`) and refused when the signature is wrong or the timestamp is more than five minutes old. A request already received (same event id, which Slack keeps on retries) is ignored.

An event only names a message, so the connector reads again the thread or the day it belongs to and builds the same item a sync would. A new message, an edit, a deletion, a reply or the deletion of a reply updates exactly the thread or the day concerned. A channel deleted in Slack is removed from Syna. A day with more than a thousand messages is left to the next sync. The rename or archive of a channel changes nothing at once: renames are picked up by the next sync, and an archived channel keeps what it had.

## Deletions

Messages deleted in the last seven days are removed by the next sync, and by the webhook as they happen. Older deletions wait for the next full sync. A channel deleted in Slack is removed from Syna through the webhook, and a channel removed from the connection loses what it imported.

## Actions

| Action | Input |
| --- | --- |
| `post_message` | `channel` of the connection, given by its id or its name, `text` (up to 4,000 characters), and optionally `thread_ts` (the timestamp of the first message) to reply in a thread. |

The text is posted as plain text. Web addresses become links, but mentions and broadcasts such as `@channel` are not triggered. The action needs `chat:write`, and the app must be in the channel.

## Errors you may see

| Message | What to do |
| --- | --- |
| Slack rejected the bot token | Copy the Bot User OAuth Token again, or reinstall the app. |
| The Slack app is missing the permission `<scope>` | Add the scope under Bot Token Scopes, reinstall and save the new token. |
| The bot is not a member of `#channel` | Type `/invite` in the channel and add the app. |
| The bot cannot see the channel `<id>` | The channel was deleted, or it is private and the app is not in it. |

## Limits

- Direct messages and group direct messages are never imported.
- Slack allows only a handful of reads per minute, so a large first import is slow.
- Without the webhook, changes older than seven days are not noticed until a full sync.
- A day with more than a thousand messages is left to the next sync when it arrives through the webhook.
- Files are listed, never downloaded.
