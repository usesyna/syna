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
| What waited for you when you joined | Things assigned to you and places that mention you from before you accepted your invitation: one notification for all of it, with what you can open. |
| Sent you a message | A new message in a direct or group conversation. |
| Replied in a thread | A reply in a thread you follow. |
| Wrote a word you follow | A message in a conversation you are in has one of the [words you follow](#words-you-follow). |
| Posted | A message in a conversation you set to **Every message**. |
| An access is about to end | A week before the last day of your access to the workspace, a project or a group, or of somebody you look after. |
| Added you to a conversation | Someone added you to a channel or a group. |
| Replied to a comment, started a discussion, resolved a discussion | Comment threads on pages and memories you take part in. |
| A scheduled message could not be sent | One of your scheduled messages failed; open it to fix it or send it now. |
| Message reminder | The time you chose with **Remind me** on a message came. |
| Reminder from a page | A date written in a page with a reminder for you came. |
| An automation stopped | Syna paused a [rule](rules.md#when-a-rule-does-not-run) you own; open it to see why and resume it. |

What each conversation notifies you about is chosen in the conversation itself: see [Conversations](conversations.md#notifications-for-a-conversation).

## Notification settings

Open **Settings, Notifications** (also from **Pause notifications** in the account menu, **Notification settings**):

- **In the bell**: always on. Mentions, replies, direct messages and due dates always reach it.
- **By email**: **Never**, or after a time from 5 minutes to 3 hours: an e-mail goes out only if the notification is still unread by then. Every e-mail has a link that turns e-mails off. When the server does not send e-mail, this line says so.
- **On this computer** (**On this phone** on a phone): a switch for push on the device you are on; your browser asks for permission. **Send a test** checks it, and **Your other devices** lists the devices you turned it on for. On iPhone and iPad, add Syna to the Home Screen first and open it from there. A device stays subscribed while its session lasts: after you sign in again, turn push on again if you want it there.
- **On this device**, in the Syna app: **Not available yet** until your server sends notifications to the app. Then it is the same switch, and the phone asks for permission the first time. The notifications page of the app offers it once as well. They travel encrypted and are opened on the device: see [What leaves the instance](../concepts/what-leaves.md#notifications-on-phones). When you lock the app, they say only that there is a new message. They stay on when you sign in again on that device. If you turned them off in the settings of the phone, **Open settings** takes you there.
- **Do not disturb**: **Every day, at these hours**, in the **Time zone** you set under **Advanced**. Nothing is e-mailed or pushed in those hours.
- **Pause**: for an hour, until tomorrow morning or for a week.
- **Conversations**: what each conversation of the workspace notifies you about, in one list.
- **Words you follow**: words that notify you when someone writes them. See [below](#words-you-follow).
- **Daily summary on Home**: whether Home shows it, and the **Projects you follow** in it.
- **How much notifications show**, under **Advanced**: what e-mails and push carry. **Only who writes and where** sends no text of messages or comments outside Syna; **Also the start of the message** sends the beginning of it; **As the workspace decided** follows each workspace. A workspace can set a ceiling: where it allows only who and where, that wins over your choice.
- **Due dates in your calendar**, under **Advanced**: a private link that shows the due dates of what is assigned to you in the calendar you use. Anyone who has the link sees titles and dates, so keep it to yourself.

## Words you follow

Add the name of a client, a product or a place in **Words you follow**, and a message that has it notifies you, even in a conversation set to **When you are mentioned**. It counts in the conversations you are in, threads included, in every workspace.

- A word is found whole: "rossi" finds "Rossi," and "ROSSÌ", not "arrossire". A phrase is found as you wrote it. The text of a link to a page does not count.
- Your own messages never notify you, and a message that also mentions you notifies you once, as a mention.
- A muted conversation, or one set to **Nothing**, stays silent. Quiet hours and pauses hold e-mail and push as for any other notification.
- Up to 50 words of 2 to 60 characters. Only you see them: they are changed in the app, never with an access token, and a token limited to a workspace or to some projects does not read them.

## Pause notifications

To be left alone for a while, open the account menu and choose **Pause notifications**: for 30 minutes, 1 or 2 hours, until tomorrow morning, until next week, or a custom time. While paused, nothing reaches your devices or your inbox: the bell keeps collecting, and e-mails wait until the pause ends. People who mention you see that you paused notifications. **Resume notifications** ends the pause.

Setting a status can pause notifications for the same time: see [Conversations](conversations.md#your-status-away-and-pausing-notifications).

Pausing and resuming, like turning push on and choosing the message text, can only be done in the app, not with an access token.

## What a workspace allows

Owners and admins decide, for the whole workspace, how much of its conversations reaches e-mail, phones and other sites, in **Settings, Chat and calls**.

| Setting | Choices | Default |
| --- | --- | --- |
| **Email and phone can show** | **Only who writes and where**: no text of a message or a comment leaves the workspace that way, whatever people choose. **Also the start of the message**: people may choose to receive it. | Also the start of the message |
| **For who doesn't choose** | The same two choices, for the people who left **How much notifications show** as the workspace decided. It counts only while the text is allowed above. | Only who writes and where |
| **Link previews** | On: the server fetches the title and description of public pages linked in messages. Off: no previews. | On |
| **Previews for bots too**, under **Advanced** | The same for links posted by bots and webhooks. It counts only while previews are on. Off, an integration cannot make the server fetch addresses it chooses. | Off |

Choosing **Only who writes and where** in **Email and phone can show** also brings the default down with it. Through the API these are the workspace settings `notification_text_limit`, `notification_text`, `link_previews` and `integration_link_previews` (`PATCH /api/v1/workspaces/{workspace_id}/settings`).
