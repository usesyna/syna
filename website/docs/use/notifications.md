---
title: Notifications
description: What reaches the bell, what also reaches your inbox and your devices, and how to be left alone: per conversation, quiet hours and pauses.
---

Syna tells you when something is for you: a mention, a reply in a thread you follow, a direct message, a comment on something you take part in, a scheduled message that could not be sent. Everything lands in the bell at the top right of every screen. E-mail and push are extra copies you choose.

## The bell

Select the bell to see your notifications, newest first, with **All** and **Unread**. Each one names who did what and where ("Daniel Okafor mentioned you in #launch") and opens the message, the thread or the page. **Mark all as read** clears the count. A count for your other workspaces shows under the list.

A notification stores where something happened, never its text. What it shows is read with your access at the moment you look: if you can no longer read the conversation or the page, it is not shown.

What notifies you:

| Notification | When |
| --- | --- |
| Mentioned you | Someone mentioned you, or a [group](conversations.md#write) you are in, in a conversation you can read, or mentioned you in a comment. |
| Sent you a message | A new message in a direct or group conversation. |
| Replied in a thread | A reply in a thread you follow. |
| Posted | A message in a conversation you set to **Every message**. |
| Added you to a conversation | Someone added you to a channel or a group. |
| Replied to a comment, started a discussion, resolved a discussion | Comment threads on pages and memories you take part in. |
| A scheduled message could not be sent | One of your scheduled messages failed; open it to fix it or send it now. |
| Message reminder | The time you chose with **Remind me** on a message came. |
| Reminder from a page | A date written in a page with a reminder for you came. |
| An automation stopped | Syna paused a [rule](rules.md#when-a-rule-does-not-run) you own; open it to see why and resume it. |

What each conversation notifies you about is chosen in the conversation itself: see [Conversations](conversations.md#notifications-for-a-conversation).

## Notification settings

Open the account menu at the bottom of the sidebar, then **Notification settings** (or your profile, **Notifications**):

- **In the app**: always on. Mentions, replies and direct messages always reach the bell.
- **Email**: **Send me emails about notifications**, and **Wait before emailing**: an e-mail goes out only if the notification is still unread after that time. Every e-mail has a link that turns e-mails off. When the server does not send e-mail, this section says so.
- **Push**: **Turn on** for the device you are on; your browser asks for permission. **Send a test** checks it, and **Other devices** lists the devices you turned it on for. On iPhone and iPad, add Syna to the Home Screen first and open it from there. A device stays subscribed while its session lasts: after you sign in again, turn push on again if you want it there.
- **Quiet hours**: **Do not disturb every day** from one time to another, in your time zone. Nothing is e-mailed or pushed in those hours.
- **Pause**: for an hour, until tomorrow morning or for a week.
- **Message text**: what e-mails and push carry. **Who and where only** sends no text of messages or comments outside Syna; **Include the text** sends the start of the message; **Follow the workspace** uses what each workspace decided. A workspace can set a ceiling: where it allows "who and where" only, that wins over your choice.
- **Conversations**: what each conversation of the workspace notifies you about, in one list.

## Pause notifications

To be left alone for a while, open the account menu and choose **Pause notifications**: for 30 minutes, 1 or 2 hours, until tomorrow morning, until next week, or a custom time. While paused, nothing reaches your devices or your inbox: the bell keeps collecting, and e-mails wait until the pause ends. People who mention you see that you paused notifications. **Resume notifications** ends the pause.

Setting a status can pause notifications for the same time: see [Conversations](conversations.md#your-status-away-and-pausing-notifications).

Pausing and resuming, like turning push on and choosing the message text, can only be done in the app, not with an access token.

## What a workspace allows

Owners and admins decide, for the whole workspace, how much of its conversations reaches e-mail, phones and other sites: **Settings**, **General**, **Notifications and link previews**.

| Setting | Choices | Default |
| --- | --- | --- |
| **What e-mails and push notifications may show** | **Who and where**: no text of a message or a comment leaves the workspace that way, whatever people choose. **The text too**: people may choose to receive it. | The text too |
| **What they show unless someone chooses otherwise** | Shown only while the text is allowed. **Who and where**, or **The text too**; each person can still change it under **Message text**. | Who and where |
| **Show previews of links** | On: the server fetches the title and description of public pages linked in messages. Off: no previews. | On |
| **Also for links posted by bots and webhooks** | Shown only while previews are on. Off, an integration cannot make the server fetch addresses it chooses. | Off |

Choosing **Who and where** as the most notifications may show also brings the default down with it. Through the API these are the workspace settings `notification_text_limit`, `notification_text`, `link_previews` and `integration_link_previews` (`PATCH /api/v1/workspaces/{workspace_id}/settings`).
