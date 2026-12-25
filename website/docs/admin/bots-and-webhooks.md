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

Owners and admins open **Settings, Chat and calls**, then **Bots** under **Advanced**, and choose **Create a bot**: a name, an emoji shown beside its messages, what it is for, and the channels it reads and writes in. Syna then shows its first key, once: give it to the program that writes for the bot. A key is what the API calls a bot token.

Each bot has a switch on its line. Switching it off stops its keys and closes its event streams at once; it stays in its conversations, and the same switch brings it back. A bot can't be deleted. **Edit** opens the rest:

- **Name**, **Emoji** and **What it is for**.
- **Keys**: **Create a key** with a name and an optional expiry. A key is shown once. **Make it again** replaces it, and the old one stops at once; **Remove** ends it. A bot has up to 10 keys. Anyone holding one can read and post as the bot in its conversations, and nowhere else.
- **Alerts to another program**: an https address on a public host where the bot receives the events of its conversations, each request signed with a secret shown once (headers `X-Syna-Delivery`, `X-Syna-Event`, `X-Syna-Timestamp` and `X-Syna-Signature`; receivers refuse timestamps more than five minutes off). You can send a test and read the recent deliveries there, and **Change the secret** when you need to. After repeated failures the events pause, with the reason, until you resume them. Without an address, the bot reads the realtime stream with its token instead.
- **Where it reads and writes**: the channels it is in. Adding a bot to a private channel takes a manager of that channel; the people of a direct or group conversation add bots to it themselves. In a channel, the **Bots and webhooks** tab of **Details** lists the bots there.

With a browser session and two-step verification on, setting the events address and rotating its secret need a second step confirmed in the last ten minutes.

### Buttons under a message

A bot can put up to five buttons under a message it posts, such as **Approve** and **Reject**: `buttons` of `POST /api/v1/conversations/{conversation_id}/messages`, each with an `id`, a `label` of up to 40 characters and a `style` (`default`, `primary` or `danger`). Anyone who can write in the conversation presses one, at a browser, guests excepted. The first press answers for everyone: the message shows who chose what, no other press is accepted, and the bot receives the event `button.pressed` with the button and the person. That person is only someone who reads the conversation: a bot that does something that matters checks who they are first.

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

### Post by e-mail

When the instance receives mail (see [E-mail and push notifications](../operate/install.md#e-mail-and-push-notifications)), each webhook also has an e-mail address, shown under it as **Email address of** its name. Mail sent or forwarded there is posted in the channel with its subject, its sender, up to 8,000 characters of text and the names of its files, not the files. Anyone who knows the address can post, so keep it private. Mail whose sender the receiving server did not verify is refused, and a mention written in a mail stays plain text. Each message is posted once, within the webhook's limit of 30 posts a minute.

Through an access token rather than a browser, adding a bot to a conversation, creating a webhook, giving a webhook a new secret and resuming a paused one are refused: they stay with a person at a browser.

## What the audit log records

Bots, their tokens and their conversations, and webhooks with their changes, are recorded in the workspace's audit log. Webhook events name the channel they belong to. See [Audit log](audit.md).
