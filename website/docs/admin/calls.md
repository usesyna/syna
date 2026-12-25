---
title: Calls
description: Turn on "Start a call" in conversations, choose the video service it links to, and know what leaves Syna when people join.
---

"Start a call" in a conversation posts a message with a link to your company's own video service. Syna carries no audio or video: people join the call in that service, in a new tab. Calls are off until an owner or an admin turns them on.

## Turn calls on

Open **Settings, Chat and calls**, then **When someone calls**, and choose how calls start:

| Choice | What a call links to |
| --- | --- |
| **No calls** | Nothing: nobody sees **Start a call**. This is the default. |
| **A new room opens** | A new room on a server you choose. **Address of the rooms**, under **Advanced**, is an https address with `{room}` where the room name goes. **Use the public Jitsi server** fills in `https://meet.jit.si/{room}`; your own Jitsi server works the same way. Each room name is random and never comes from the conversation, its project or its people. |
| **The caller's link is used** | The link each person saved once (a Zoom personal room, a Google Meet or Teams link). **Services allowed for links**, under **Advanced**, limits which hosts are accepted, for example `zoom.us, meet.google.com`; empty accepts any https link. |
| **The caller's link, or a room** | The link the person saved, or a new room on your server when they have none. |
| **A Google Meet meeting is created** | A new Google Meet meeting made with the Google account of the person who starts the call; someone who has not connected one uses their own link. Offered when the server has Google sign-in set up. |

The choice is saved as you make it. Rooms start working once their address is saved. Changing these settings takes a browser session: an access token cannot.

Each person saves their own link in **Settings, Profile and appearance**, **Your meeting link**, or when they start their first call. Links are https only and are stored without user names or passwords.

## What people can do

Anyone who may post in a conversation can start a call there, guests included in their channels; an archived conversation refuses. A person starts at most 5 calls a minute, and a conversation gets at most 10. A call message can be replied to and deleted, which takes its link with it, but not edited.

## Keep a register of calls

In **Settings, Chat and calls**, open **Record calls in** under **Advanced** and choose a database of the workspace, or **Nowhere**. From then on, each call started in a channel adds a row to it:

- the title names the channel, the date and the time;
- the first date property gets the time of the call;
- the page of the row says who started it and links to the call message, which in turn shows the row;
- a call started in the [chat of a row](../use/conversations.md#the-chat-of-a-database-row) fills the relation properties that point at that row's database.

The row takes the level of the channel, or the database's when that is higher. Direct and group conversations, private channels and the chats of rows limited to some people are never registered. The row is created as the person who started the call: if they cannot edit the database, the call goes through and has no row. Syna records nothing that is said. You can add notes or a transcript to the page of the row afterwards, or ask an agent to.

## What leaves Syna

The room name and everyone's audio and video go to the service you chose, under its own rules. Anyone who has the link can try to join as that service allows, so a link is only as private as the service makes it, and confidentiality levels do not apply inside a call. For confidential work, run your own Jitsi server or use links with a waiting room.

Inside Syna the link stays with the readers of the conversation. Memory, search, notification e-mails and push notifications only say that someone started a call. Bots added to a conversation read it like anyone else there, so they receive the link in their events too. The [audit log](audit.md) records who started a call, where, and the host, never the link. Calls are not recorded or transcribed. An agent connected with the conversations option can list the calls it can read, and their rows, but it cannot start one.

How people use calls is in [Conversations](../use/conversations.md#start-a-call).
