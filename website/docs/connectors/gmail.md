---
title: Gmail connector
nav: Gmail
description: Import the Gmail conversations you label for Syna, one item per conversation, and save draft replies. It never sends mail.
---

The Gmail connector imports the Gmail conversations you choose for Syna, one item per conversation, and keeps them up to date through the mailbox history. It can save a draft reply in a conversation. It never sends mail. A Gmail connection is usually personal: one person connects their own mailbox. For the setup steps and rules shared by all connections, see the [overview](index.md).

## Choose what is imported

Nobody wants a whole mailbox imported by accident, so by default the connector imports only the conversations carrying a Gmail label named `syna`:

1. In Gmail, choose the plus sign next to Labels in the left column, name the label `syna` and create it.
2. Apply it to the conversations Syna should know, from the label button above an open conversation.
3. To label mail automatically, type a search in the Gmail search box (for example `from:board@acme.example`), open the search options, choose Create filter, tick Apply the label, pick `syna` and choose Create filter.

Other labels can be chosen instead (the setup lists them), and a Gmail search can narrow them further. With labels, a conversation must carry one of them and match the search. A search alone works too, written as in the Gmail search box. The connection needs at least one label or a search, so that a whole mailbox is never imported by accident. Spam, trash and unsent drafts are never imported.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Labels (`labels`) | `syna` | Import the conversations carrying at least one of these Gmail labels. `spam` and `trash` are refused. |
| Search (`query`) | empty | A Gmail search, for example `from:board@acme.example after:2026/01/01`. With labels, a conversation must match both. Leave the labels empty to use the search alone. |

The sign-in fields are Sign-in method (`auth`), Act as user (`impersonate`) and OAuth client ID (`client_id`), with the secrets `service_account_json`, `client_secret` and `refresh_token`.

## What it needs

Both sign-in methods start in the Google Cloud console: select or create a project, then open APIs & Services, Library, search for Gmail API and choose Enable.

The connector uses two scopes:

- `https://www.googleapis.com/auth/gmail.readonly`: to read conversations, labels and the history.
- `https://www.googleapis.com/auth/gmail.compose`: only for the draft reply action. Google has no scope limited to drafts, and this one would allow sending. The connector has no code that sends: its tests check that no send endpoint exists or is ever called. Leave this scope out if you do not use the action. Importing keeps working.

### OAuth (personal connections)

Until a guided sign-in exists, the refresh token is obtained once by hand:

1. Open Google Auth Platform (APIs & Services, OAuth consent screen). Set the audience to Internal for a Google Workspace domain. An External app must be published, because while it is in Testing Google expires its authorizations after 7 days. Under Data access, add the two scopes above.
2. Open Credentials, Create credentials, OAuth client ID, type Web application, and add `https://developers.google.com/oauthplayground` as an authorized redirect URI. Copy the client ID and the client secret.
3. Open the OAuth 2.0 Playground at `https://developers.google.com/oauthplayground`, choose the settings gear, tick Use your own OAuth credentials and enter the client ID and secret. In step 1 enter the two scopes separated by a space, choose Authorize APIs and sign in with the mailbox to import. In step 2 choose Exchange authorization code for tokens and copy the refresh token.
4. In the connection, choose the sign-in method `oauth` and fill the OAuth client ID (`client_id`), the OAuth client secret (`client_secret`) and the refresh token (`refresh_token`).

### Service account (Google Workspace only)

A service account has no mailbox of its own. It reads a mailbox of your domain through domain-wide delegation. Personal `@gmail.com` accounts cannot use this method.

1. Open IAM & Admin, Service accounts, Create service account, then Keys, Add key, Create new key, JSON.
2. A Workspace super admin opens the Admin console, Security, Access and data control, API controls, Manage domain wide delegation, Add new, and enters the client ID of the service account (`client_id` in the file) with the two scopes above, separated by a comma.
3. In the connection, choose `service_account`, paste the whole content of the key file (`service_account_json`), and fill Act as user (`impersonate`) with the address of the mailbox.

### When the check fails

The check explains what to fix: the Gmail API not enabled, a label that does not exist (with the steps above), a search Gmail does not understand, an authorization revoked or expired, or domain-wide delegation missing (with the client ID and the scopes to add).

## What is imported

| Item | Identifier | Notes |
| --- | --- | --- |
| Conversation | Gmail thread id | Type `email`. Title: the subject. Author: the sender of the first message. Labels: the user labels on its messages. |

The body is plain text, one section per message with its sender, recipients, date and attachment names, then the text:

- The plain text part is preferred. An HTML-only message is converted to text (paragraphs, line breaks and list items kept, scripts and styles dropped).
- The quoted history is trimmed conservatively: below an attribution line such as "On Mon, 2 Mar 2026, Grace wrote:" (also in Italian, French, German and Spanish) followed by quoted lines, a trailing block of quoted lines, an Outlook header block, and Gmail's quote and signature blocks in HTML. Answers written between quoted lines are kept. When trimming would leave nothing, the whole text is kept.
- A signature is removed only after the standard `-- ` line.
- Attachments are listed by name. Their content is not imported.

The metadata keeps the mailbox, the participants, the number of messages and the attachment names. Bodies are cut at 200,000 characters with a note. The link opens the conversation in Gmail in the right account (`authuser`).

## Restricted content

The connector never marks items as restricted. Everything in a mailbox is private to its owner, and Gmail has no narrower audience inside a conversation, so there is nothing to distinguish. Who sees the items is decided by the connection in Syna: its project, its level and, for a personal connection, whether it is private to its owner. Choose the labels of a shared connection with that in mind.

## How syncs work

The first sync records the history id of the mailbox, then lists the selection page by page, saving its position after each page. Later syncs read the mailbox history from the saved id and fetch again only the conversations it mentions:

- A conversation of the selection with a new or changed message is read again.
- A conversation that lost its label, had messages deleted or moved to spam or trash, and is no longer in the selection is removed. A deleted conversation is removed.
- New mail in a conversation outside the selection changes nothing.

Gmail keeps the history for about a week. When the saved id is too old, the connector lists the selection again. Conversations that left it during the gap are removed at the next full sync. Changing the labels or the search lists the new selection.

## Real-time updates

There are none. Changes arrive at the sync interval of the connection. Gmail push notifications go through Cloud Pub/Sub, carry only a new history id, and need a watch renewed at least every 7 days, so the connector does not use them.

## Deletions

A conversation that loses its label, or is deleted or moved to spam or trash, is removed by the next sync that reads the mailbox history. When the history gap described above happens, the removal waits for the next full sync.

## Actions

| Action | Input |
| --- | --- |
| `create_draft_reply` | `thread_id` (the external id of the conversation item) and `body` (plain text). |

The action saves a draft reply in the conversation, addressed to the sender (or its Reply-To address, or to the recipients when the last message is from the mailbox itself), with the subject and the threading headers of a reply. The draft waits in Gmail for its owner to review and send it. Only conversations of the selection are accepted.

## Limits

- No real-time updates.
- Deciding whether a changed conversation is in the selection lists the selection once per sync that sees changes, so keep it focused (a label, or a narrow search).
- Attachments are listed by name only.
- Bodies are cut at 200,000 characters.
