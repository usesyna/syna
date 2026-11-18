# Syna Confluence connector

Imports pages, blog posts and their comments from Confluence Cloud spaces (`https://<site>.atlassian.net`), keeps them up to date, and can create pages and add comments from Syna. Confluence Data Center and Server are not supported.

## API token

The connector signs in with the email of an Atlassian account and an API token of that account:

1. Sign in to https://id.atlassian.com/manage-profile/security/api-tokens with the account Syna should use. A dedicated account makes it clear in Confluence what Syna changed.
2. Choose **Create API token** (not the variant with scopes), give it a name and an expiry date, and copy it.
3. Save the account email and the token in the connection. Renew the token before it expires.

The account needs these permissions on every imported space:

- View: to import pages, blog posts and comments.
- Add pages, Add comments: only to use the matching actions.

What the account cannot see, Syna cannot import: pages restricted to other people are simply not returned.

## What is imported

| Item         | Identifier                | Notes                                                                                                                                    |
| ------------ | ------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Page         | `<content id>`            | Title, body, labels, space, ancestors and parent page, last editor. The creator is the author. Blog posts are the same, marked `kind: blogpost`. |
| Comment      | `comment-<comment id>`    | Footer and inline comments, as children of their page. An inline comment starts with the passage it is about. Replies point to their parent comment in the metadata. |

Identifiers are the content ids of Confluence, so renaming or moving a page changes nothing.

Bodies are converted from the Confluence storage format to Markdown: headings, lists, tables, code, links, task lists, mentions (written as `@Name`), panels and expandable sections. Macros that only show other content (table of contents, child pages, page trees) are left out. A macro with no text version, such as a diagram, becomes a short placeholder like `_[drawio macro]_`, and an unknown macro keeps its body, so nothing readable disappears. A link to another page is kept as the page title, because the storage format holds no address for it. Attachments are not imported.

Each item links back to its page, a comment to the page scrolled to that comment.

### Restricted content

Pages with view restrictions are handled according to the setting "Restricted content". A page is restricted when it, or any page above it, limits who can view it; the comments of a restricted page are restricted too.

- `skip` (default): restricted pages and their comments are not imported. When a page becomes restricted, it is removed from Syna.
- `import`: they are imported and marked as restricted, so that Syna stores them at the highest confidentiality level of the workspace. When a page becomes restricted or stops being so, it is updated with the matching mark.

Changing the setting makes the next sync a full one, so it applies to content already read as well; while the connection is active that sync starts at once.

Restrictions are noticed when a page is read again, which happens when it is edited. A restriction added to a page, or to a page above it, without editing the page is applied by the next full sync, or by the real-time updates when they report it. Restrictions set on a folder are not detected.

## How a sync works

Per space, a sync reads the pages and blog posts changed since the previous one, oldest change first, and then the comments changed since the previous one, because a new comment does not change its page. It saves its position after every page of results, so an interruption or a rate limit never restarts it from the beginning. A space the account can no longer read is reported without blocking the others. "Import from" bounds the first sync to what was updated on or after that date.

Each sync starts ten minutes before the newest change it has seen: Confluence indexes content a little after it is saved and compares dates by the minute, in the time zone of the account. Reading a page twice does no harm.

## Real-time updates

Confluence Cloud has no webhook settings of its own; events come from an app or relay that you control, or from an automation rule. The connection address and a webhook secret are shown in the connection.

The request must carry the secret in one of two ways:

- a signature, `X-Hub-Signature: sha256=<hex HMAC-SHA256 of the body>`, for apps and relays that sign what they send;
- the secret itself in an `X-Syna-Webhook-Secret` header, for senders that can only add fixed headers, such as an automation rule.

Every request is verified and refused otherwise. A delivery already received (same `X-Atlassian-Webhook-Identifier`, which must differ for every delivery and stay the same on retries) is ignored. When the header is missing, the `event`, the content id and the `timestamp` of the payload stand in for it; a request with neither is refused.

The payload names the event and the content, in the usual shape of Confluence events:

```json
{"event": "page_updated", "timestamp": 1772323200000, "page": {"id": "30001", "spaceKey": "DOCS"}}
```

Handled events: `page_created`, `page_updated`, `page_removed`, `page_trashed`, `page_restored`, the same for blog posts (`blog_created` and so on, with a `blog` object), and `comment_created`, `comment_updated`, `comment_removed` (with a `comment` object). Only identifiers are taken from the payload; the page or comment is read again from the API, so a webhook and a sync produce the same item. The event name can also travel in the address (`?event=page_updated`) when the sender cannot put it in the body.

To use an automation rule: in Confluence, create a rule whose trigger is the event to follow (for example a page being published) and whose action is **Send web request**, with the method POST, the address of the connection with `?event=page_updated`, the header `X-Syna-Webhook-Secret` set to the webhook secret, a header `X-Atlassian-Webhook-Identifier` whose value changes with every run, and a custom body such as `{"page": {"id": "{{page.id}}"}}`. Make one rule per event.

## Deletions

Pages in the trash are found by every incremental sync and removed. Pages and comments removed, trashed, or moved to a space outside the connection are removed at once through the webhook. Everything else, including archived pages, comments deleted in Confluence, and the comments of a page that was trashed and restored, is settled by the next full sync, which removes what it did not read and brings back what it should.

## Actions

- `create_page`: space, title, body, optionally a parent (the id of a page, or its exact title in the same space). Without a parent the page goes at the top of the space.
- `add_comment`: id of a page or blog post, body. The comment goes at the bottom of the page.

Text is sent as plain paragraphs. Both actions only write to the spaces of the connection.

## Limitations

- Personal spaces are not listed during setup; type their key (it starts with `~`) to import one.
- Spaces, pages and comments are read with the permissions of the account, so what is imported depends on it.

## Tests

From the repository root:

```bash
uv run --package syna-connector-confluence pytest connectors/confluence
```
