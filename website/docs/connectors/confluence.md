---
title: Confluence connector
nav: Confluence
description: Import pages, blog posts and comments from Confluence Cloud spaces, and create pages and add comments from Syna.
---

The Confluence connector imports pages, blog posts and their comments from Confluence Cloud spaces (`https://<site>.atlassian.net`), keeps them up to date, and can create pages and add comments from Syna. It works with Confluence Cloud only. To bring in a whole Confluence Data Center or Server, once, see [Move from Confluence and Jira Data Center](../admin/atlassian-data-center.md). For the setup steps and rules shared by all connections, see the [overview](index.md).

## What it needs

The connector signs in with the email of an Atlassian account and an API token of that account:

1. Sign in to `https://id.atlassian.com/manage-profile/security/api-tokens` with the account Syna should use. A dedicated account makes it clear in Confluence what Syna changed.
2. Choose Create API token (not the variant with scopes), give it a name and an expiry date, and copy it.
3. Save the account email (`email`) and the token (`api_token`) in the connection. Renew the token before it expires.

The account needs these permissions on every imported space:

- View: to import pages, blog posts and comments.
- Add pages, Add comments: only to use the matching actions.

What the account cannot see, Syna cannot import. Pages restricted to other people are not returned. Spaces, pages and comments are read with the permissions of the account, so what is imported depends on it.

For real-time updates, the secrets also take a webhook secret (`webhook_secret`), a value of your choice that the sender signs with or sends as a header.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Confluence site (`site_url`) | required | Address of your Atlassian Cloud site, for example `https://acme.atlassian.net`. If you paste the address of a page, the part from `/wiki` on is dropped. |
| Spaces (`spaces`) | none | Keys of the spaces to import, for example `DOCS`. Personal spaces are not listed during setup: type their key, which starts with `~`. |
| Blog posts (`blog_posts`) | off | Import the blog posts of the spaces as well as their pages. |
| Comments (`comments`) | on | Import the footer and inline comments of the imported pages. |
| Import from (`start_date`) | empty | Import only pages updated on or after this date. Empty imports the whole history. |
| Restricted content (`restricted_content`) | `skip` | `skip` or `import`, for pages with view restrictions. See below. |

## What is imported

| Item | Identifier | Notes |
| --- | --- | --- |
| Page | `<content id>` | Title, body, labels, space, ancestors and parent page, last editor. The creator is the author. Blog posts are the same, marked `kind: blogpost`. |
| Comment | `comment-<comment id>` | Footer and inline comments, as children of their page. An inline comment starts with the passage it is about. Replies point to their parent comment in the metadata. |

Identifiers are the content ids of Confluence, so renaming or moving a page changes nothing. Each item links back to its page, and a comment to the page scrolled to that comment.

Bodies are converted from the Confluence storage format to Markdown: headings, lists, tables, code, links, task lists, mentions (written as `@Name`), panels and expandable sections.

- Macros that only show other content (table of contents, child pages, page trees) are left out.
- A macro with no text version, such as a diagram, becomes a short placeholder like `_[drawio macro]_`.
- An unknown macro keeps its body, so nothing readable disappears.
- A link to another page is kept as the page title, because the storage format holds no address for it.
- Attachments are not imported.

## Restricted content

A page is restricted when it, or any page above it, limits who can view it. The comments of a restricted page are restricted too. The setting Restricted content decides what Syna does with them:

- `skip` (default): restricted pages and their comments are not imported. When a page becomes restricted, it is removed from Syna.
- `import`: they are imported and marked as restricted, so Syna stores them at the highest confidentiality level of the workspace. When a page becomes restricted it is raised to that level. When it stops being restricted, it stays at that level until a person accepts or keeps it (see [restricted content](index.md#restricted-content)).

Changing the setting makes the next sync a full one, which applies the new choice to content already read.

Restrictions are noticed when a page is read again, which happens when it is edited. A restriction added to a page, or to a page above it, without editing the page is applied by the next full sync, or by the real-time updates when they report it. Restrictions set on a folder are not detected.

## How syncs work

Per space, a sync reads the pages and blog posts changed since the previous one, oldest change first, and then the comments changed since the previous one, because a new comment does not change its page. It saves its position after every page of results, so an interruption or a rate limit never restarts it from the beginning. A space the account can no longer read is reported without blocking the others. Import from bounds the first sync to what was updated on or after that date.

Each sync starts ten minutes before the newest change it has seen, because Confluence indexes content a little after it is saved and compares dates by the minute, in the time zone of the account. Reading a page twice does no harm.

## Real-time updates

Confluence Cloud has no webhook settings of its own. Events come from an app or relay that you control, or from an automation rule. The connection address and a webhook secret are shown in the connection.

The request must carry the secret in one of two ways:

- a signature, `X-Hub-Signature: sha256=<hex HMAC-SHA256 of the body>`, for apps and relays that sign what they send;
- the secret itself in an `X-Syna-Webhook-Secret` header, for senders that can only add fixed headers, such as an automation rule.

Every request is verified and refused otherwise. A delivery already received is ignored, using `X-Atlassian-Webhook-Identifier`, which must differ for every delivery and stay the same on retries. When the header is missing, the `event`, the content id and the `timestamp` of the payload stand in for it. A request with neither is refused.

The payload names the event and the content, in the usual shape of Confluence events:

```json
{"event": "page_updated", "timestamp": 1772323200000, "page": {"id": "30001", "spaceKey": "DOCS"}}
```

Handled events are `page_created`, `page_updated`, `page_removed`, `page_trashed` and `page_restored`; the same for blog posts (`blog_created` and so on, with a `blog` object); and `comment_created`, `comment_updated`, `comment_removed` and `comment_restored` (with a `comment` object). Only identifiers are taken from the payload. The page or comment is read again from the API, so a webhook and a sync produce the same item. The event name can also travel in the address (`?event=page_updated`) when the sender cannot put it in the body.

### Using an automation rule

In Confluence, create a rule whose trigger is the event to follow (for example a page being published) and whose action is Send web request, with:

- the method `POST`;
- the address of the connection with `?event=page_updated`;
- the header `X-Syna-Webhook-Secret` set to the webhook secret;
- a header `X-Atlassian-Webhook-Identifier` whose value changes with every run;
- a custom body such as `{"page": {"id": "{{page.id}}"}}`.

Make one rule per event.

## Deletions

Pages in the trash are found by every incremental sync and removed. Pages and comments removed, trashed, or moved to a space outside the connection are removed at once through the webhook. Everything else is settled by the next full sync, which removes what it did not read and brings back what it should. That covers archived pages, comments deleted in Confluence, and the comments of a page that was trashed and restored.

## Actions

| Action | Input |
| --- | --- |
| `create_page` | `space`, `title`, `body`, optionally `parent` (the id of a page, or its exact title in the same space). Without a parent the page goes at the top of the space. |
| `add_comment` | `page` (the id of a page or blog post), `body`. The comment goes at the bottom of the page. |

Text is sent as plain paragraphs. Both actions write only to the spaces of the connection.

## Limits

- Confluence Cloud only.
- Attachments are not imported.
- Restrictions set on a folder are not detected.
- Personal spaces are not listed during setup. Type their key.
