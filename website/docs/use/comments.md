---
title: Comments
description: Discuss a page, a database row or a memory item in threads, suggest edits for an editor to accept, and resolve threads when you are done.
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

Page mentions and citations keep the same secrets as in pages: a reader who cannot open the target sees a placeholder with no title. See [Pages](pages.md#cite-a-source-and-link-a-page).

A person you mention is notified when they can read the page or item. When you mention someone who cannot, Syna tells you after posting, so that you can share the content with them another way.

### Mention someone who has not joined yet

Whoever manages the workspace finds, after the members in the `@` menu of pages, comments and open channels, the group **Invited**: the people with an invitation still valid. A mention of them reads in grey, with their address and **Pending**. Everyone else reads **Invited person**, also in what is exported, searched or answered by Syna; a public page names nobody.

- **Until they join** a mention gives no access and sends nothing.
- **When they join** they get one notification with the places that mention them, the latest first, together with the things [assigned to them](databases.md#assign-to-someone-who-has-not-joined-yet). It lists only what they can open then. If they cannot open any of it, nothing is said. Comments and messages name their account from then on, without counting as edited; a page shows their name and its text and history do not change.
- **If the invitation expires** the mention stays and reads **Invitation expired**. A new link brings back **Pending**.
- **If the invitation is withdrawn** the mention stays in the text and names nobody. A new invitation to the same address does not bring it back.

You can edit your own comments (they are shown as edited) and delete them. Admins of the project can delete any comment. Deleting the first comment of a thread that has replies leaves a placeholder so the replies keep their context.

Anyone who can read a comment can add or remove an emoji reaction.

## Suggest an edit

A suggestion proposes a change to one block of a page or a row, without changing it. Anyone who can read the page can make one, viewers included.

Select some text and choose **Suggest an edit**. Then pick what you propose for that block:

- **Rewrite**: change how it reads;
- **Add below**: add text after it;
- **Remove**: take the whole block away.

You can add a line that says why, then choose **Send suggestion**. A block that holds more than text, or a link you cannot open, cannot be rewritten: you can add below it or remove it.

The suggestion is a comment thread that shows the old and the new text, so people can reply to it. An editor of the page chooses **Accept**, which changes the page, or **Reject**. Its author can choose **Take back**. Deciding resolves the thread. If the block changed after the suggestion was made, a rewrite or a removal can no longer be accepted: suggest it again on the new text.

Agents can suggest edits too, and accept or reject them when a person asks.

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
| `POST /pages/{page_id}/suggestions` | Suggest an edit of one block. |
| `POST /comment-threads/{thread_id}/suggestion/accept` | Accept a suggestion; `/suggestion/reject` rejects it or takes it back. |
