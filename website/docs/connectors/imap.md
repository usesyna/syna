---
title: IMAP mail connector
nav: IMAP mail
description: Import conversations from selected IMAP folders and route them by sender, folder or mailbox.
---

The IMAP mail connector imports one email item per conversation. Choose the folders Syna should read and where their items should go. For the setup and access rules shared by all connections, see the [connections overview](index.md).

## Connect your mailbox

1. Enable IMAP with your mail provider. In Syna, enter the IMAP hostname and username exactly as the provider gives them.
2. Choose the provider's security mode and port. The default is TLS on connect (`ssl`) on port 993. For STARTTLS, choose `starttls` and enter the provider's port, usually 143. Both modes verify the server certificate. The explicit `none` setting uses an unencrypted connection, including during sign-in.
3. Enter the mailbox password in the secret field. If your provider requires an app password, create one for Syna and use it here. Accounts that allow only OAuth sign-in cannot use this connector.
4. Choose folders from the list and run the connection check. The check verifies sign-in and read-only access to each folder.

## Choose what is imported

The default selection is `INBOX`. To share only project mail, create a folder such as `Projects/Acme` in your mail client and use a mail rule to file messages there. Select that folder in Syna. Select subfolders individually. Trash, junk, spam, drafts and their subfolders are excluded, as are messages flagged as drafts or deleted.

| Setting | Default | Meaning |
| --- | --- | --- |
| Host and username | Required | Server and login for this mailbox. For an internal server, the operator can grant access through `SYNA_CONNECTOR_ALLOWED_HOSTS`. |
| Security and port | `ssl`, 993 | How Syna connects to the server. |
| Mailbox label (`mailbox_label`) | Empty | Optional name shown in the connection check. |
| Folders (`folders`) | `INBOX` | Folders to search for conversations. |
| Maximum age (`max_age_days`) | No limit | Start with messages received within this many days. Earlier messages from the same conversation are included when available in the selection. |

## Conversations and routing

A reply updates the conversation it belongs to, including when it arrives in another selected folder. Syna follows the message identifiers in mail headers. Unrelated messages can share a subject and still appear as separate items.

Each item shows the subject, participants, dates and readable text, with quoted replies trimmed. HTML-only mail becomes plain text. Attachment names are listed without fetching file contents. Inline images are skipped. A notice appears when a conversation exceeds the 200,000-character body limit, when one message text is larger than 1 MiB, or when a conversation has more than 100 messages.

Use **Authors** or the `sender` field to route by the first sender. Use **Labels** to match any folder represented in the conversation. The `folder` field identifies the first message's folder, with alphabetical order breaking ties between copies. The `mailbox` field is the login followed by `@` and the hostname. For example, a rule can match the label `Projects/Acme` and the sender `ada@example.org` together.

## Later syncs

Syna checks for new UIDs in each folder, saves progress in batches and rebuilds conversations that receive new mail. A folder whose server identifiers are renumbered is listed again. Reading mail leaves it unseen if it was unseen before.

Deleting or moving a message out of the selected folders does not remove its existing Syna item. A later reply refreshes that conversation with the messages still available.
