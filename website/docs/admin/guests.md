---
title: Guests
description: Invite people from outside the company into named channels, know what they can and cannot reach, and make a guest a member when the time comes.
---

A guest is someone from another company who takes part in some of your channels: a client, a contractor, a partner. A guest is a member of the workspace with the role `guest`, and that role reaches almost nothing.

## What a guest can do

- Read and write in the channels they were added to, up to the clearance they were given, with their whole history.
- Use threads, reactions, files, voice messages, polls, emoji, commands and the bots of those channels.
- Open a direct conversation only with people they already share a conversation with, and see only those people. A conversation counts only while the guest can still read it: if a channel's level was raised above their clearance, its people drop out of what they see, even though the membership remains.
- Keep their own profile, status and notification settings.

## What a guest never reaches

Projects, pages, databases, whiteboards, memory, search, Ask Syna, the member list, the settings. Guests also cannot read the chat of a database row, forward a message, make a row from one, or press the buttons of a bot. Every other part of the app shows "This part of Syna isn't available to guests", and every other route of the API refuses them. A guest is never in the audience of anything in the memory: when the assistant is asked a question in a channel with a guest in it, it does not answer from the memory. Guests have no personal workspace, and they cannot use the agent server.

A rule never posts in a channel that has a guest in it. See [Rules](../use/rules.md).

## Invite a guest

Open the channel, then **Details**, **Members**, **Invite a guest**:

1. Enter one or more e-mail addresses, one per line or separated by commas.
2. Read the sentence under them: the guest will read the whole history of the channel and see who takes part in it, and how many people will read it, guests included.
3. Choose **Create invitations**. Each address gets its own link, shown once: copy each one and send it to its person.

The person opens the link and creates an account with a name and a password. A link works once. An invitation stops working if the channel became private, guests were switched off, or the person who invited can no longer invite guests.

### Who can invite guests

Owners and admins choose it in **Settings, People and access**, **Who can invite guests**. The line also lists the guests there are now, with their channels.

| Choice | Who brings guests in | API value |
| --- | --- | --- |
| **Only the people who manage it** | Owners and admins. This is the default. | `admins` |
| **Whoever manages a channel too** | Also the managers of a channel, into that channel. | `managers` |
| **Nobody** | Guests are switched off. Invitations not yet accepted stop working. | `off` |

The change applies at once, and **Invite a guest** in a channel follows it: a channel manager sees it only while the workspace allows managers to invite. Through the API it is the workspace setting `guests` (`PATCH /api/v1/workspaces/{workspace_id}/settings` with `{"guests": "managers"}`).

## Remove a guest

In the channel, **Details**, **Members**, open the guest and choose **Remove from this channel**. They can no longer read or write there. If it was their only channel, their account stays but reaches nothing.

To close every channel at once, open **Settings, People and access**, **Who can invite guests**. Next to each guest, **Suspend** stops them from reading and writing until you choose **Reactivate**, and **Remove** takes them out of the workspace. What they wrote stays, with their name.

## Make a guest a member

**Make a member…**, from the same place, opens a preview: choose a role and a clearance, and Syna shows how many public channels, pages and projects they would read with them. Confirm with **Make a member**. The change is recorded in the audit log as `member.convert_guest`.
