# Syna Slack connector

Imports the conversations of the channels you choose in an external Slack workspace, keeps them up to date, and can post messages back. It is unrelated to the built-in team chat of Syna: this connector reads a Slack workspace that your company already uses.

Direct messages and group direct messages are never imported. Private channels are left out unless you decide otherwise (see "Private channels").

## Create the Slack app

Slack only lets an app read what its workspace gave it, so you create a small app of your own. Create it inside your workspace and do not distribute it: apps distributed publicly face much tighter limits on how often they can read history.

1. Go to https://api.slack.com/apps and choose **Create New App**, **From scratch**. Name it (for example "Syna") and pick the workspace.
2. Under **OAuth & Permissions**, **Bot Token Scopes**, add:
   - `channels:read` and `channels:history`: list and read public channels.
   - `users:read`: show people by name instead of by identifier.
   - `groups:read` and `groups:history`: only to import private channels.
   - `chat:write`: only to post messages from Syna.
3. Choose **Install to Workspace**. Copy the **Bot User OAuth Token** (it starts with `xoxb-`).
4. Add the app to every channel to import: open the channel in Slack and type `/invite`, then choose the app. The app only reads channels it belongs to.
5. Save the token in the connection. The connection check lists the exact scopes that are still missing, if any.

When you add a scope later, choose **Reinstall to Workspace** and save the new token.

## Settings

| Setting             | Default | Meaning                                                                                              |
| ------------------- | ------- | ---------------------------------------------------------------------------------------------------- |
| `channels`          | none    | The channels to import, chosen from the list the app can see (name, members, public or private).      |
| `restricted_content` | `skip` | `skip` or `import`, for private channels. See below.                                                 |
| `start_date`        | empty   | Import only conversations from this day on. Empty means the whole history of each channel.            |

Secrets: `bot_token` (required) and `signing_secret` (only for real-time updates).

## What is imported

A person who lands on an item from an answer should find a whole conversation they can read without opening Slack, so the unit is the conversation and not the single message:

| Item                   | Identifier                         | Content                                                                                  |
| ---------------------- | ---------------------------------- | ---------------------------------------------------------------------------------------- |
| Thread                 | `<channel id>:thread:<first ts>`   | The first message and all its replies, in order. Titled `#channel: <first line>`.        |
| Day of a channel       | `<channel id>:day:<YYYY-MM-DD>`    | The top-level messages of one day that have no replies. Titled `#channel on <date>`.      |

Threads are single items, however long: replies make no sense without their first message. Messages without replies are too short to be useful alone, so they are grouped per channel and per day. A message that gets its first reply moves from its day to a new thread. Days are UTC days, and the times in the text are UTC.

In the text of an item:

- people are shown by their display name (`@Ada`), channels as `#name`, links as Markdown links, `*bold*` and `~strike~` as Markdown, emoji as characters (`:tada:` becomes 🎉, unknown ones as `(party parrot)`), and code is kept as written;
- each message starts with its author and its time, and the time is a link to the message in Slack, so every message has a permalink; the item itself links to its first message;
- files are listed by name with their link in Slack, never downloaded; the text of link previews and of messages posted by apps is kept as a quotation;
- joins, topic changes and other system notices are left out.

Each item belongs to its channel (`parent_external_id` is the channel id), which is how Syna removes everything of a channel in one step. Metadata: kind (`thread` or `day`), channel name and id, whether it is private, number of messages and the participants.

### Private channels

- `skip` (default): private channels are not imported. If a channel that was imported becomes private, everything imported from it is removed from Syna.
- `import`: private channels are imported and every item is marked restricted, so Syna stores them at the highest confidentiality level of the workspace and only people allowed to see that level can read them. The app must be a member of the private channel, and needs `groups:read` and `groups:history`.

Removing a channel from the connection also removes what was imported from it.

## How a sync works

The first sync reads each channel from its creation (or from `start_date`) in stretches of thirty days and saves its position after each one, so an interruption or a rate limit never restarts it from the beginning. Slack allows only a handful of reads per minute: a very large workspace takes a while on the first run.

Later syncs read again the last seven days of each channel, because Slack gives no list of what changed. This picks up edits and deletions of messages, and new or removed replies to threads of the last seven days. To save requests, a thread is read again only when its replies or its first message changed. A day whose messages were all deleted is removed.

Limits of reading by schedule, which the webhook closes:

- a reply added to, or edited in, a thread older than seven days is not noticed, and neither is an edit of a reply in a recent thread;
- a thread or a day deleted more than seven days ago stays until the next full sync, which removes whatever is no longer in Slack.

A channel that is renamed is read again from the start at the next sync, because titles carry the name. A channel the app can no longer read is reported with the others still synchronized.

## Real-time updates

Optional. With the signing secret saved, Slack pushes changes as they happen:

1. In your Slack app open **Event Subscriptions** and turn them on.
2. Request URL: the address shown in the connection. Slack checks it by sending a `url_verification` request carrying a `challenge` value, which the address must send back as the body of its answer; the connector authenticates that request and `url_verification_challenge` returns the value to echo.
3. Under **Subscribe to bot events** add `message.channels` (and `message.groups` for private channels) and `channel_deleted` (and `group_deleted`). Do not add `message.im` or `message.mpim`.
4. Save the **Signing Secret** (Basic Information) in the connection.

Every request is checked against its `X-Slack-Signature` (HMAC-SHA256 of `v0:<timestamp>:<body>`) and refused when the signature is wrong or the timestamp is more than five minutes old. A request already received (same event id, which Slack keeps on retries) is ignored.

An event only names a message, so the connector reads again the thread or the day it belongs to and builds the same item a sync would. A new message, an edit, a deletion, a reply or the deletion of a reply updates exactly the thread or the day concerned. A channel deleted in Slack is removed from Syna. A day with more than a thousand messages is left to the next sync. The rename or archive of a channel changes nothing at once: renames are picked up by the next sync, and an archived channel keeps what it had.

## Actions

- `post_message`: posts a message to a channel of the connection, given by its id or its name, optionally as a reply in a thread (`thread_ts`, the timestamp of the first message). The text is posted as plain text: web addresses become links, but mentions and broadcasts such as `@channel` are not triggered. Needs `chat:write`, and the app must be in the channel.

## Errors an admin may see

| Message                                              | What to do                                                                    |
| ---------------------------------------------------- | ----------------------------------------------------------------------------- |
| Slack rejected the bot token                         | Copy the Bot User OAuth Token again, or reinstall the app.                     |
| The Slack app is missing the permission `<scope>`    | Add the scope under Bot Token Scopes, reinstall and save the new token.        |
| The bot is not a member of `#channel`                | Type `/invite` in the channel and add the app.                                 |
| The bot cannot see the channel `<id>`                | The channel was deleted, or it is private and the app is not in it.            |

## Tests

From the repository root:

```bash
uv run --package syna-connector-slack pytest connectors/slack
```
