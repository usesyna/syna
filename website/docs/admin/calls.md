---
title: Calls
description: Turn on "Start a call" in conversations, choose the video service it links to, and know what leaves Syna when people join.
---

"Start a call" in a conversation posts a message with a link to your company's own video service. Syna carries no audio or video: people join the call in that service, in a new tab. Calls are off until an owner or an admin turns them on.

## Turn calls on

Open **Settings**, **Calls**, and choose how calls start:

| Choice | What a call links to |
| --- | --- |
| **Off** | Nothing: nobody sees **Start a call**. This is the default. |
| **Rooms on a server** | A new room on a server you choose, through a **Link template**: an https address with `{room}` where the room name goes. **Use Jitsi's public server** fills in `https://meet.jit.si/{room}`; your own Jitsi server works the same way. Each room name is random and never comes from the conversation, its project or its people. |
| **People's own meeting links** | The link each person saved once (a Zoom personal room, a Google Meet or Teams link). **Allowed services** limits which hosts are accepted, for example `zoom.us, meet.google.com`; empty accepts any https link. |
| **Both** | A new room on your server, unless the person saved their own link. |

Press **Save**. Changing these settings takes a browser session: an access token cannot.

Each person saves their own link in **Account**, **Profile**, **Meeting link**, or when they start their first call. Links are https only and are stored without user names or passwords.

## What people can do

Anyone who may post in a conversation can start a call there, guests included in their channels; an archived conversation refuses. A person starts at most 5 calls a minute, and a conversation gets at most 10. A call message can be replied to and deleted, which takes its link with it, but not edited.

## What leaves Syna

The room name and everyone's audio and video go to the service you chose, under its own rules. Anyone who has the link can try to join as that service allows, so a link is only as private as the service makes it, and confidentiality levels do not apply inside a call. For confidential work, run your own Jitsi server or use links with a waiting room.

Inside Syna the link stays with the readers of the conversation. Memory, search, notification e-mails and push notifications only say that someone started a call. Bots added to a conversation read it like anyone else there, so they receive the link in their events too. The [audit log](audit.md) records who started a call, where, and the host, never the link. There is no recording or transcription, and no agent server tool for calls.

How people use calls is in [Conversations](../use/conversations.md#start-a-call).
