---
title: Comments
description: Discuss a page, a database row or a memory item in threads, on the whole of it or on one passage, and resolve them when you are done.
---

Comments let people discuss content where it lives: a question on a sentence of a page, a correction on an imported ticket, a note on a database row. Comments are grouped in threads, and each thread is open or resolved.

You can comment on:

- pages, database rows included;
- memory items: imported sources, files, notes and facts.

Whiteboards and conversations do not take comments.

## Who can see and write comments

A thread is visible to exactly the people who can read what it is on, at the moment they look. Anyone who can read it can comment, viewers included.

When the target becomes unreadable for you (its level is raised above your clearance, or it goes to the trash), its threads, their comments and even their count disappear for you. They come back when the target does. See [Access](../concepts/access.md).

## Comment on a passage

You can open a thread on a whole page or item, or on a passage of a page. A thread on a passage keeps a quote of the passage as it read when the thread was opened, up to 1,000 characters.

If the passage is later deleted from the page, the thread stays and is shown as detached, with its original quote. The anchor carries no comment text, so it never reaches the memory or a [public link](../admin/public-links.md).

## Write a comment

A comment holds up to 10,000 characters of text with bold, italic, underline, strikethrough, code and links. Inside a comment you can also:

- mention a person;
- mention a page;
- cite a memory item.

Page mentions and citations follow the same rules as in pages: a reader who cannot open the target sees a placeholder with no title. See [Pages](pages.md#cite-a-source-and-link-a-page).

A person you mention is notified when they can read the page or item. When you mention someone who cannot, Syna tells you after posting, so that you can share the content with them another way.

You can edit your own comments (they are shown as edited) and delete them. Admins of the project can delete any comment. Deleting the first comment of a thread that has replies leaves a placeholder so the replies keep their context.

Anyone who can read a comment can add or remove an emoji reaction.

## Resolve a thread

Resolve a thread when the discussion is over. The person who opened it, or an editor of the page or item, can resolve it and reopen it later. Lists of threads show open threads by default, and resolved ones on request.

You can also list the threads you opened, replied to or were mentioned in, across the content you can still read, with what is new in each.

Being mentioned, a reply in a discussion you take part in, a new discussion and a resolved one reach your notifications. See [Notifications](notifications.md).

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `GET /comment-threads?target_type=page&target_id=...` | Threads of a target (`page` or `memory_item`), open by default; `status` can be `open`, `resolved` or `all`. |
| `GET /comment-threads/counts` | Open and resolved threads per target. |
| `GET /comment-threads/mine` | Threads you opened, replied to or were mentioned in, with unread counts; `status` filters them. |
| `POST /comment-threads` | Open a thread, with an optional `anchor` quote. |
| `POST /comment-threads/{thread_id}/comments` | Reply. |
| `POST /comment-threads/{thread_id}/resolve` | Resolve; `/reopen` reopens. |
