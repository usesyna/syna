---
title: Conversations
description: Talk in channels and direct conversations next to the work: threads, mentions, reactions, pins, saved and scheduled messages, search, your status, and asking Syna in a thread.
---

Conversations are where a team talks: a channel for a project, a direct conversation between two people, a group of a few. They sit in the same workspace as the pages and memory they are about, and what is said in them can become searchable knowledge for exactly the people who can read it.

Everything here is in the **Conversations** section of the sidebar: **Threads**, **Saved** and **Drafts & scheduled** at the top, then the channels grouped by project, then **Direct messages**. The **+** next to the section title starts a new channel or a new message, and **Browse channels** lists the channels you can join.

## Read a conversation

A conversation has three tabs: **Messages**, **Files** and **Pinned**. It opens at the first message you have not read, under a line that says **New messages**, and a button at the bottom says how many more there are.

- **Jump to a day**: select the day at the top of the messages for the latest ones, last week, last month, the very beginning, or a date.
- **Move with the keyboard**: Option+Up and Option+Down (Alt on Windows and Linux) open the conversation above or below in the sidebar; add Shift for the next one with something to read.

### What did I miss?

When there is more than a little to read, **What did I miss?** appears where the new messages start. Syna reads them and tells you in up to five sentences what was asked of you, what was decided and what is still open. Each sentence opens the message it comes from. Only you see the answer, and nothing of it is kept.

It uses the model of the workspace, within its [external processing limit](../admin/models-and-usage.md#the-external-processing-ceiling): a conversation above that limit is not sent. The answers of the assistant and the titles of linked pages are left out. Guests are not offered it, and you can ask 60 times an hour.

## Who can read a conversation

| Kind | Who reads it |
| --- | --- |
| Public channel | Everyone who can open its project, up to the channel's level. They can preview it and join. |
| Private channel | Only its members. Workspace owners and admins too must be added to read it. |
| Direct conversation | Only the two of you. |
| Group conversation | Only the people in it, up to nine. |

A channel belongs to a project and has a confidentiality level, like a page: its messages take that level. The top of every conversation says who can read it ("Everyone in Dispatch 3.0 launch up to Internal", "Only its 3 members"); **Details** shows the rest. Direct and group conversations belong to no project and have no level. See [Roles, levels and projects](../concepts/access.md#private-audiences).

Everyone who can read a conversation can write in it, viewers included. The exception is an [announcement channel](#announcement-channels).

## Start a channel or a message

- **New channel**: choose the project, a name (up to 80 characters, such as `release-planning`), a topic, **Public** or **Private**, and the level. You need the editor role in the project. A public channel can be found and joined by everyone who reads the project at that level; a private one only by the people you add.
- **New message**: pick one person, or several to start a group. Only the people you pick can read it.
- **Browse channels** lists the public channels of the projects you reach, and the private ones you are in. Open one with **Preview** to read it before you **Join**.

To group conversations your own way, choose **New section…** from the menu next to the **Conversations** title, then **Move to section** in the menu of a conversation: see [Sidebar](sidebar.md#your-own-sections-for-conversations).

## The chat of a database row

A database row, such as a client or a job, has its own chat. Open the row and select **Chat**; the first message starts it, and **Open in Messages** shows it with your other conversations. Whoever can open the row reads and writes it, guests excepted, and it takes the project, the level and the name of the row. On a database that limits each row to its people (**Who sees the rows**), only those people read the chat, and bots and webhooks have no part in it. A row that is private for another reason has no chat. A row's chat is not listed in **Browse channels**, and its messages are not kept as knowledge.

## Write

Type in the box at the bottom and press Enter to send; Shift+Enter starts a new line. A message holds up to 40,000 characters and up to 10 files, each within the upload limit of the instance (25 MB unless the operator changed `SYNA_UPLOAD_MAX_MB`).

- **Formatting**: a row of buttons over the box makes text bold, italic or struck through, and adds links, lists, quotes and code. Hide or show it with **Aa**; Syna remembers your choice on this device.
- **Mentions**: type `@` to pick a person, a channel, a page or a memory. `@here` reaches everyone in the conversation who is online, `@everyone` everyone in it. If you mention someone who cannot read the conversation, the box tells you before you send: the mention will not reach them. In an open channel, whoever manages the workspace can also [mention someone who has not joined yet](comments.md#mention-someone-who-has-not-joined-yet).
- **Pages and memories** you mention appear as chips. Each reader sees them with their own access: a page they cannot open shows as restricted, without its title.
- **Links** to public web pages get a preview with the title, description and site name; no image is fetched. Remove a preview from its own **×**. An admin can turn previews off for the workspace; links posted by bots and webhooks get none unless the admin allowed it (see [Notifications](notifications.md#what-a-workspace-allows)).
- **Groups**: mention several people at once, such as `@design`. Owners and admins create groups in **Settings, Chat and calls**, **Groups to mention**, or among the [groups of people](../admin/people.md#groups), which can also open projects; every member can see and mention them. A mention of a group notifies only those of its people who can read the conversation, and gives access to nothing. A workspace has up to 100 groups of up to 200 people each.
- **Commands**: type `/` for the commands you can use here: `/help`, `/shrug`, `/topic` to show or change the topic, `/mute`, `/status`, and the commands of the bots in the conversation.
- **Snippets**: type `/` and part of the name of a [snippet](pages.md#blocks-columns-and-the-menu) to insert its text, at the start or in the middle of a message. Nothing is sent until you press Enter.
- **Emoji**: the emoji button, or `:name:` for the workspace's custom emoji. New ones are added in **Settings, Chat and calls**, **Workspace emoji**, by everyone or only by the people who manage the workspace.

When the workspace has a model, **Improve the text** appears next to the box once you have written something: shorter, longer, clearer, more formal, friendlier, more direct, corrected, in another language, or what you ask for in your own words. You see the proposal first and **Replace** puts it in the box; nothing is sent until you press Enter. It is not offered in a conversation above the [external processing limit](../admin/models-and-usage.md#the-external-processing-ceiling), nor to guests.

In a direct conversation, a line above the box shows the other person's local time when it differs from yours.

### Undo a message just sent

For 15 seconds after you send a message, **Undo send** appears under it. It deletes the message and puts the text back in the box. It is offered for messages of text only: not with files, and not after an edit or a reply.

### Drafts

What you write and do not send is kept as a draft and follows you to your other devices. Only you can read it. **Drafts & scheduled** in the sidebar lists your drafts, with **Keep writing**, above the scheduled messages; the entry shows when you have one or the other. A draft is kept for 30 days on the server, and only the 300 most recent ones.

### Translate a message

**Translate** in the menu of a message shows it in the language you use Syna in, under the original. Only you see the translation and it is not kept; the message stays as it was. The entry appears when the workspace has a model and the conversation is within its [external processing limit](../admin/models-and-usage.md#the-external-processing-ceiling). Names of people and the pages mentioned are not sent to the model. The answers of Syna are not translated, and guests are not offered it.

## Voice messages

Select **Record a voice message** next to the message box, speak, then **Finish the recording**, or **Discard the recording**. It goes with the message you send, and a recording stops by itself after 10 minutes. Your browser asks for permission to use the microphone the first time. A voice message plays in place, with its wave, its length and a speed of 1, 1.5 or 2 times.

When the operator has set up a model for it (see [Model providers](../operate/model-providers.md#written-transcripts-of-voice-messages)), Syna writes out what is said under the recording, a moment after you send it. The text is for reading: search does not find it. A recording above the workspace's [external processing limit](../admin/models-and-usage.md#the-external-processing-ceiling) is not sent to the model, and in direct and group conversations any limit keeps it in Syna.

## Video clips

**Add more**, then **Record a video**, records your camera or your screen with your voice. **Stop** shows you the clip: **Add to the message** puts it with the files of the message, **Record again** starts over. A clip lasts at most 5 minutes, less when the upload limit of the instance is small: with the usual 25 MB it is a little over 2 minutes, and the window says how long before you start. Recording needs an address with HTTPS and an up to date browser, and phones cannot record their screen. A clip plays in the message; what is said in it is not written out.

## GIFs

**Add more**, then **GIFs of the workspace**, opens the GIFs people of the workspace added. Find one by its words and pick it: it joins the files of the message. **Add a GIF** puts a file of yours in the library, up to 8 MB and 1200 pixels a side, and not too long for its size, for everyone but guests; a workspace keeps up to 300. Syna asks no outside service for GIFs, so nobody learns what you look for. Whoever may add emoji may add GIFs (**Settings, Chat and calls**, **Who adds emoji**); the person who added one, or an admin, removes it, and messages that carry it keep it.

## Polls

Select **New poll** next to the message box, write the question and 2 to 10 options, choose whether **People can choose several options**, and **Post**. Everyone in the conversation, guests included, votes and sees who chose what. You can change your vote while the poll is open. Its author, or a manager of the channel, can **Close the poll**.

### Edit, delete, react, pin, save

Hover a message, or use its **More actions** button, for what you can do with it:

- **Reply in thread** opens the thread beside the conversation. A reply can also be sent to the channel with **Also send to channel**.
- **Edit** your own message; it shows "(edited)" and keeps its earlier versions. **Delete** removes it for everyone, here and in search; a deleted message that had replies leaves a placeholder so the thread stays readable.
- **Add reaction** with any emoji, or with one of the three you used last; select a reaction to add or remove yours.
- **Pin to conversation** keeps a message in the **Pinned** tab of the conversation, for everyone.
- **Save for later** puts it in your **Saved** list, which only you see. The S key does the same on a selected message.
- **Forward…** posts the message, quoted, in another conversation of the same workspace, with a note of yours if you want one. The files stay where they are. A message of a channel goes only to a channel at its level or above, or to a direct or group conversation.
- **Create a task or decision…** makes a row of a database you can edit: choose the database and a title. The page of the row quotes the message and links back to it, and the row takes at least the level of the conversation. The message then shows the row with its status, which you can change there. Those who can read the database see the quote.
- **Mark unread from here** and **Copy link** do what they say.

Answers of the assistant, posts of rules and system lines cannot be forwarded or made into a row. Guests can do neither.

## Files of a conversation

The **Files** tab shows what was posted in the conversation, threads included, newest first: the pictures in a grid, then the documents. Each leads back to its message.

## Threads

A thread keeps the replies to one message together. Starting a thread's message, replying in it or being mentioned in it makes you follow it; **Follow thread** and **Stop following** change that. **Threads** in the sidebar lists the threads that replied to you or mentioned you, the ones with something new first.

## Send later

Write a message, then use the arrow beside **Send** and choose **Send later**: in 30 minutes, in 3 hours, tomorrow morning, Monday morning, or a date and time at least a minute away. Times are on the clock of the workspace, and the dialog says which zone.

**Drafts & scheduled** in the sidebar lists what waits, what was sent recently and what could not be sent, with **Send now**, **Edit**, **Reschedule** and **Delete**. A message is not sent when, at its time, you can no longer write in the conversation or the channel was archived: it stays in the list with the reason, and the text is yours to keep. You can have up to 100 messages waiting.

## Find a message

The search button at the top of a conversation searches that conversation, or all the conversations you can read. Type a few words; it shows the 50 newest matches. Messages also appear in the workspace search and in Ask Syna, for the people who can read them, when the conversation keeps its messages as knowledge (see below).

## Start a call

When your workspace has calls turned on, the top bar of a conversation has a **Start a call** button, and a thread has **Start a call in this thread**. It posts a message that says you started a call, with a **Join** button that opens your company's own video service in a new tab and the name of that service next to it. There is no audio or video inside Syna: the call happens in Meet, Zoom, Jitsi or whichever service your workspace uses.

Depending on how an admin set calls up, the link is a new room on the company's server, or your own meeting link. If your workspace uses people's own links and you have not saved yours, Syna asks for it the first time; you can change or remove it later in **Settings, Profile and appearance**, **Your meeting link**. A call message notifies like any message and can be replied to and deleted, but not edited. Syna does not know when a call ends. A workspace can also keep a register of its calls, one row of a database for each: see [Calls](../admin/calls.md#keep-a-register-of-calls).

Everyone who reads the conversation can open the link, and so can bots added to it, which receive it like any message. Anyone who gets the link can try to join, as the video service allows. Search, notification e-mails and push notifications only say that someone started a call. How an admin turns calls on is in [Calls](../admin/calls.md).

## Ask Syna in a conversation

Mention **@Syna** in a channel, a thread or a direct conversation and the assistant answers in the thread of your question, citing its sources. Choose **Syna** in the composer's **@** menu, or type `@Syna` in full: it becomes a mention when you send. Guests are not offered it, and a mention sent with an access token, through the API or an agent, stays plain text. The sources under the answer are ones everybody in the conversation can read. It uses only memory that every person who can read the conversation can read, so its answer never shows one of them something they could not open. When a guest is in the conversation, or nothing all of them can read covers the question, it says so in one sentence instead of answering.

Only the person who asked is notified. A reader who joins later and cannot read every source of an answer sees the message without its text. The assistant answers up to 500 questions per workspace per day, and a few per person and per conversation every ten minutes.

## Notifications for a conversation

**Notify me about**, in the **More** menu at the top of a conversation, chooses what reaches your notifications from it:

| Choice | What notifies you |
| --- | --- |
| Every message | Each new message. The default for direct conversations. |
| Mentions and threads I follow | Mentions of you and replies in threads you follow. The default for channels. |
| Nothing | Nothing; new messages still show as unread. |

**Mute** dims the conversation in the sidebar and hides its counts. See [Notifications](notifications.md) for e-mail, push, quiet hours and pausing.

## Your status, away and pausing notifications

Open the account menu at the bottom of the sidebar (your name):

- **Update your status**: an emoji and up to 100 characters ("In a meeting", "On holiday"), cleared after a time you choose or never. **Pause notifications until then** pauses them for the same time.
- **Set yourself as away** shows you as away until you set yourself active again. Without it you show as online while Syna is open, and away when you are idle everywhere.
- **Pause notifications** for 30 minutes, 1 or 2 hours, until tomorrow morning, until next week, or a custom time. While paused, nothing reaches your devices or your inbox; everything still waits in Syna.

Your status, away and a running pause are shown next to your name to the people who already see you: the members of your workspaces, and the guests who share a conversation with you. A status is something you typed for your colleagues: it never goes to a model, into memory or search, into an e-mail or out through the agent server.

## Report a message or block a person

**Report**, in the **...** menu of a message, tells the owners and admins of the workspace. See [What people report](../admin/people.md#what-people-report).

**Block** stops a person from reaching you. Open their profile, from their name on a message or from **Profile** in your direct conversation, and choose **Block**. In a direct conversation it is also in the **...** menu at the top. From then on, in all your workspaces:

- they can no longer write to you directly or call you;
- what they write in channels, group conversations and comments is folded, as "Message from a person you blocked". **Show** opens it;
- their mentions, replies and reactions do not notify you, on any device or by email.

They are not told. If they write to you, their message stays marked as not sent, because it cannot be delivered. You cannot write to them either until you unblock them.

Blocking does not change what either of you can open, and a task they assign to you still reaches you. To unblock someone use the same places, or **Settings, Security**, **Blocked people**.

## Manage a channel

The people who manage a channel (its creator, whoever a manager makes manager, and the admins of its project among those who can read it) use **Details**:

- **About**: the topic, shown at the top of the channel, a description, and a **Welcome message** of up to 2,000 characters. Each person who joins from then on sees it until they select **Got it**.
- **Members**: add people, make someone a manager, remove someone. Adding someone to a private channel lets them read its whole history.
- **Access**: public or private, the level, and **Keep messages as searchable knowledge**. A change that lets more people read the channel shows how many would start reading it and its messages, and asks you to confirm.
- **Access**, **Only managers post**: see [announcement channels](#announcement-channels).
- **Archive channel**: the history stays readable, nobody can write. **Unarchive** brings it back.

Leave a channel from **More**, **Leave channel**.

The chat of a row has no settings of its own: it follows its row.

### Announcement channels

With **Only managers post** turned on, only the people who manage the channel start messages in it. Everyone else reads, reacts and replies in threads.

## What becomes knowledge

When **Keep messages as searchable knowledge** is on, which is the default, a channel's messages become memory items a few seconds after they are posted, with the channel's project and level. A private channel's messages are also limited to its members. Search, Ask Syna and rules find them for the same people who read the channel. Turn it off and the messages stay in the channel only.

Direct and group conversations are kept as knowledge for the people in them only, unless an admin turned that off for the workspace (**Settings, AI and usage**, **Direct messages**). One limit: the direct messages of a person who does not reach the workspace's default project are not used by Ask Syna or search.

What the assistant and rules post never goes into the memory.

## Guests

A guest is someone from outside the company invited into one or more channels. They read and write there and use emoji and commands, and reach nothing else: no projects, pages, memory or search. Guests are marked as such next to their name. Inviting guests is for admins, or for channel managers when the workspace allows it: see [Guests](../admin/guests.md).

## Bots and integrations

Messages that no person wrote carry a label: **Bot** for a bot of the workspace, **Integration** for an incoming webhook, a connection or an automation rule. Point at the label to see which. See [Bots and incoming webhooks](../admin/bots-and-webhooks.md) and, for rules that post in a channel, [Rules](rules.md#posting-in-a-channel).
