---
title: Other servers
nav: Other servers
description: Work on another Syna server from the window of your own, and what each of the two servers can see.
---

If you have an account on two Syna servers, such as the one of your company and the one of a community, you can add the second to the first and open it from the workspace switcher. Both admins have to allow it: see [Links with other servers](../admin/other-servers.md).

## Add a server

1. Open Settings, Other servers, and write the address of the other server as you see it in the browser.
2. Your browser goes to that server. Sign in there as usual. Your own server never sees that password.
3. Choose one workspace or all of them, and whether the link may only read or also write. Then allow it.
4. You come back to your settings, and the server is in the switcher. You can give it a name and an icon of your choice. Only you see them.

A link belongs to you alone. Nobody else on your server can use it or see that it exists, except that the admin finds the address in the audit log.

## What you can do from here

- Browse its workspaces and projects, and read its pages. A page opens to read, with a button that opens it on its own server to write.
- Read its databases, view by view, and change the title and the simple values of a row. If somebody changed the row in the meantime, nothing is overwritten and you are shown the new version.
- Search it. The words you type go to that server only, and the search of your own server never includes its results.
- See its notifications, with a count in the switcher, and mark them as read.

The name and the address of the server stay at the top of everything you open there. Syna never copies anything from one server to the other.

A row you change from here is changed by you, so the [rules](rules.md) of that server start as they do for your other edits. The [agents](agents.md) that wait for a change in the database do not.

Conversations, whiteboards, HTML pages, creating and deleting stay on the other server. So does live editing. Images from the web and embeds inside its pages appear as links.

## What each server can see

| Server | What it sees |
| --- | --- |
| Yours | Everything you open passes through it, and it keeps none of it. It stores the address, your name and email there, the name and icon you chose, and the encrypted key of the link. |
| The other one | Requests made as you, from the address of your server, for what you open. It sees nothing of your own server beyond its address. |

As with any server you sign in to, whoever runs yours could in principle read what passes through it. Link a server only from one you trust with that content.

## When it does not work

If the other server is off, slow, or of a version too different from yours, its pages say so and the rest of Syna keeps working. "The link has ended" means that it was removed there, that a password changed, or that it was not used for 30 days: choose Link again.

## Remove a server

Settings, Other servers, open the server, Remove. The key is deleted here right away and the other server is told to end the link. If it does not answer, Syna keeps trying. You can also end the link from the other side, in Settings, Agents and apps.

Changing your password on either server ends the link at once, and so does ending your other sessions. Link again afterwards.
