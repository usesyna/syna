---
title: Bots and incoming webhooks
description: Let other systems take part in conversations: bots that read and post in the conversations they are added to, and webhooks that only post in one channel.
---

Two ways let a system outside Syna write in conversations. Both are labelled everywhere their messages appear, and their text is treated as untrusted input by everything derived from it.

| | A bot | An incoming webhook |
| --- | --- | --- |
| What it is | An account of its own, with tokens | An address and a secret |
| Where it acts | The conversations it is added to | One channel |
| What it can do | Read the history, post, reply, edit and delete its own messages, react, upload files, offer slash commands, receive events | Post messages |
| Who sets it up | Owners and admins of the workspace | A manager of the channel, or an admin who reads it |

## Bots

Open **Settings**, **Bots** (owners and admins), then **Add a bot** with a name, what it does and an emoji shown beside its messages. A new bot reaches nothing until it has a token and is in a conversation.

A bot's page has four tabs:

- **About**: its name and description, and **Switch off**, which stops its tokens and closes its event streams at once. It stays in its conversations; **Switch on** brings it back.
- **Tokens**: **Create token** with a name and an optional expiry. A token is shown once; it can be rotated and revoked. A bot has up to 10 tokens. Anyone holding one can read and post as the bot in its conversations, and nowhere else.
- **Events**: an https address on a public host where the bot receives the events of its conversations, each request signed with a secret shown once (headers `X-Syna-Delivery`, `X-Syna-Event`, `X-Syna-Timestamp` and `X-Syna-Signature`; receivers refuse timestamps more than five minutes off). **Send a test** checks it, **Recent deliveries** shows what was sent. After repeated failures the events pause, with the reason, until you resume them. Without an address, the bot reads the realtime stream with its token instead.
- **Conversations**: **Add to a channel**. Adding a bot to a private channel takes a manager of that channel; the people of a direct or group conversation add bots to it themselves. In a channel, the **Bots and webhooks** tab of **Details** lists the bots there.

With a browser session and two-step verification on, setting the events address and rotating its secret need a second step confirmed in the last ten minutes.

### What a bot never reaches

Pages, memory, search, Ask Syna, member lists and the read state of its conversations: every other route of the API refuses a bot token. It can read the display name of a member of one of its conversations, and of nobody else. It never receives what comes from the memory: answers of the assistant and posts of rules are left out of its history, its stream and its events. A bot may mention people, never `@everyone` or `@here`. A bot posts as many messages a minute as a person, and makes at most 600 requests a minute to its conversations.

## Incoming webhooks

In the channel, open **Details**, **Bots and webhooks**, **Add a webhook**:

1. Give it a name, and the name shown as author of its posts.
2. Choose how it signs in: **Secret in a header** (`Authorization: Bearer <secret>`) or **Signed requests**.
3. Choose **Create webhook**, and copy the address and the secret: the secret is shown once.

The system then sends `POST` requests with a JSON body to the address:

```json
{ "text": "Deploy of **dispatch-api** 3.0.0-rc3 finished.", "title": "Deploys", "thread_key": "rc3" }
```

`text` is Markdown, as in a message; `title` is shown in bold above it; posts with the same `thread_key` go to the same thread. The answer is `{"message_id": ...}`.

With **Signed requests**, each request carries `X-Syna-Timestamp` (Unix seconds, at most five minutes from the server's clock) and `X-Syna-Signature`: `sha256=` followed by the hex HMAC-SHA256, keyed with the secret, of the timestamp, a dot and the raw body. A signed request is accepted once.

A webhook posts at most 30 times a minute, with a body of up to 256 KB. A wrong address and a wrong secret get the same `404`. **Recent requests** lists the latest requests with their outcome, never their content. **Pause**, **New secret** and **Revoke** do what they say; a revoked address cannot be brought back. A webhook may mention people, and also `@everyone`: whoever created it chose to let that system speak in the channel.

Through an access token rather than a browser, adding a bot to a conversation, creating a webhook, giving a webhook a new secret and resuming a paused one are refused: they stay with a person at a browser.

## What the audit log records

Bots, their tokens and their conversations, and webhooks with their changes, are recorded in the workspace's audit log. Webhook events name the channel they belong to. See [Audit log](audit.md).
