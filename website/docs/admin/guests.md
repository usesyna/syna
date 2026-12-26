---
title: Guests
description: Invite people from outside the company into named channels, share single pages with them, know what they can and cannot reach, and make a guest a member when the time comes.
---

A guest is someone from another company who takes part in some of your channels: a client, a contractor, a partner. For someone from outside who works in a whole project, invite an [external person](people.md#invite-someone-from-outside-the-company) instead. A guest is a member of the workspace with the role `guest`, and that role reaches almost nothing: those channels, and the single pages and databases somebody shares with them.

## What a guest can do

- Read and write in the channels they were added to, up to the clearance they were given, with their whole history.
- Use threads, reactions, files, voice messages, polls, emoji, commands and the bots of those channels.
- Open a direct conversation only with people they already share a conversation with, and see only those people. A conversation counts only while the guest can still read it: if a channel's level was raised above their clearance, its people drop out of what they see, even though the membership remains.
- Read the [pages and databases shared with them](#share-a-page-with-a-guest), and comment on them if they were allowed to.
- Keep their own profile, status and notification settings.

## What a guest never reaches

Projects, whiteboards, memory, every page and database that was not shared with them, search, Ask Syna, the member list, the settings. Guests also cannot read the chat of a database row, forward a message, make a row from one, or press the buttons of a bot. Every other part of the app shows "This part of Syna isn't available to guests", and every other route of the API refuses them. A guest is never in the audience of anything in the memory: when the assistant is asked a question in a channel with a guest in it, it does not answer from the memory. Guests have no personal workspace, and they cannot use the agent server.

A rule never posts in a channel that has a guest in it. See [Rules](../use/rules.md).

## Invite a guest

Open the channel, then **Details**, **Members**, **Invite a guest**:

1. Enter one or more e-mail addresses, one per line or separated by commas.
2. Read the sentence under them: the guest will read the whole history of the channel and see who takes part in it, and how many people will read it, guests included.
3. Choose **Create invitations**. Each address gets its own link, shown once: copy each one and send it to its person.

The person opens the link and creates an account with a name and a password. A link works once. An invitation stops working if the channel became private, guests were switched off, or the person who invited can no longer invite guests.

An address can be invited as a member too. Each link gives what it says and nothing more: the guest link opens the channels, and anything assigned to the person waits until they accept the invitation as a member, or until an admin makes them a member.

### Who can invite guests

Owners and admins choose it in **Settings, What each person can do**, **Invite guests**. The guests there are now, with their channels, are in **People and access**, **Guests**.

| Choice | Who brings guests in | API value |
| --- | --- | --- |
| **Who manages the workspace** | Owners and admins. This is the default. | `admins` |
| **Whoever manages a channel too** | Also the managers of a channel, into that channel. | `managers` |
| **Only these groups** | Also the people of the groups you pick, into the channels and pages they manage. | `groups` |
| **Nobody** | Guests are switched off. Invitations not yet accepted stop working. | `off` |

The change applies at once, and **Invite a guest** in a channel follows it: a channel manager sees it only while the workspace allows managers to invite. Through the API it is the workspace setting `guests` (`PATCH /api/v1/workspaces/{workspace_id}/settings` with `{"guests": "managers"}`).

## Share a page with a guest

Open the page or the database, choose **Share**, then **People**. The list says who can see it and why, with guests marked **External**. Under **Share with one person**, pick a guest who is already in the workspace, then choose:

- **What they can do**: read, or read and comment. A guest never edits.
- **For how long**: until you remove it, or up to a day you pick.
- **Pages inside this one too**: off unless you turn it on. When it is on, pages added inside later are shared as well. For a database, it opens the pages of its rows.

The guest finds the page under **Shared with you** in the sidebar, and nothing else of the project. The address the team uses for the page takes them there too.

What they read is limited in these ways:

- The confidentiality ceiling always holds. A page above the clearance of the guest, or above that of the person who shared it, stays closed, even inside a page shared with everything in it. The clearance that counts is the one they have today.
- When the person who shared a page can no longer read it, for example because they left, the guest stops reading it too. The page shows it as **Stopped**, until somebody who may share it chooses **Confirm**.
- A page made private stops being shared, and the preview says with whom. If it is opened again, share it again.
- Private pages, HTML pages, whiteboards and single rows cannot be shared this way.
- Links and mentions of what was not shared show no title, and names of people are hidden. Relations and rollups leave out what the guest does not read. Rows limited to some people never show.
- A guest who may comment sees only the discussions they started. The team reads them with the other comments of the page, and an answer carries the name of who wrote it. A guest gets no notification of an answer: they find it on the page.
- Search, Ask Syna, exports, access tokens and connected agents do not reach shared pages.
- A page or a view shows at most 2,000 rows or pages, and says when there is more.

Who can invite guests can also share pages: owners and admins, or, with **Whoever manages a channel too** or in one of the chosen groups, admins of the project and the author of the page. With **Nobody**, no page can be shared with a guest; what was already shared stays open until someone removes it.

To stop, open **Share**, **People** and choose **Remove** next to the guest. The page closes at once, even where they have it open. **Settings, People and access**, **Guests** lists the pages each guest can open. Every change is in the audit log. Pages moved to another workspace stop being shared.

## Remove a guest

In the channel, **Details**, **Members**, open the guest and choose **Remove from this channel**. They can no longer read or write there. If it was their only channel, their account stays but reaches nothing.

To close every channel at once, open **Settings, People and access**, **Who can invite guests**. Next to each guest, **Suspend** stops them from reading and writing until you choose **Reactivate**, and **Remove** takes them out of the workspace. What they wrote stays, with their name.

## Make a guest a member

**Make a member…**, from the same place, opens a preview: choose a role and a clearance, and Syna shows how many public channels, pages and projects they would read with them. Confirm with **Make a member**. The change is recorded in the audit log as `member.convert_guest`.
