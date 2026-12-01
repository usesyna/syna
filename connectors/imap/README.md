# Syna IMAP mail connector

Imports selected mail folders as conversations, one Syna email item per thread. The connector opens folders read-only with IMAP `EXAMINE` and reads headers and text with `BODY.PEEK`. Reading leaves the mailbox and its seen flags intact.

## Connect a mailbox

1. Enable IMAP for the account and enter the provider's IMAP hostname, port and login name.
2. Enter the password in the connection's secret field. If your provider requires an app password, generate one for this connection and enter it there. The provider must support IMAP password authentication.
3. Choose folders from discovery. The default is `INBOX`. To import a narrower selection, create a folder such as `Projects`, move or copy the desired mail there, and select that folder.
4. Run the connection check. It signs in and opens each selected folder read-only. A missing or excluded folder must be removed from the selection.

| Setting | Default | Purpose |
| --- | --- | --- |
| `host`, `username` | Required | IMAP server and account login. A private server requires the operator to allow its hostname or network in `SYNA_CONNECTOR_ALLOWED_HOSTS`. |
| `security` | `ssl` | `ssl` starts with TLS. `starttls` requires a successful TLS upgrade before login. Both verify the server certificate and hostname. Explicitly choosing `none` sends credentials and mail over an unencrypted connection. |
| `port` | `993` | Set the port specified by the provider, usually 143 for STARTTLS or plain IMAP. |
| `mailbox_label` | Empty | Display name used in the connection check. The routing identifier is always `username@host`. |
| `folders` | `["INBOX"]` | Exact folder names returned by the server. Select each subfolder you want to import. |
| `max_age_days` | Empty | Start the first listing with IMAP `SINCE`, using the server's received date. A matching message brings in its connected conversation from the selected folders. |
| `password` (secret) | Required | Mailbox password or app password, stored separately from settings. |

Discovery excludes non-selectable folders. Trash, junk, spam and drafts folders and their subfolders are excluded by special-use flags or common names. The connector also skips messages marked deleted or draft inside selected folders.

## Conversations and routing

The root message's Message-ID identifies each conversation across folders and UID changes. A long identifier is hashed. References and In-Reply-To link messages even if the original is outside the selection. Messages without reply links remain separate regardless of subject. For a message missing its own ID, a fingerprint of its headers and text substitutes for the ID.

Each message contributes its From, To, Cc, date, attachment names and readable text. Plain text is preferred. HTML-only mail is converted to text, and quoted history and signatures are trimmed. The connector treats mail as source data. It reads MIME structure and part headers to locate the body. Attachment payloads stay on the server, and inline images are skipped. The conversation body is limited to 200,000 characters, including the truncation notice. At most 1 MiB of each text part and 100 messages of one conversation are read, and a conversation cut that way is marked as truncated.

| Routing condition | Value |
| --- | --- |
| `authors` | Name or address of the conversation's first sender. |
| `labels` | All selected folders containing messages in the conversation. Use this to match any contributing folder. |
| `fields.sender` | First sender's email address, for example `ada@example.org`. |
| `fields.folder` | Folder of the first message. If copies exist in several folders, the alphabetically first folder wins. |
| `fields.mailbox` | IMAP login followed by `@` and the configured host, for example `ada@imap.example.org`. |

The metadata also records the participants, message count, attachment names and whether the body is full or truncated. The first message is the root when present, otherwise the earliest available message.

## Syncs and limitations

A sync takes an upper UID bound for each selected folder and searches for eligible UIDs above its saved position. For each changed conversation it follows Message-ID, References and In-Reply-To with IMAP header searches in all selected folders (after 25 searches in a folder, one pass over its headers builds an index that answers the rest), then reads the matching messages again. A new reply therefore updates the original item with the full conversation. Copies carrying the same Message-ID contribute their folder labels and count as one message.

Progress is checkpointed every 50 candidate messages and at folder completion. Each folder keeps its UIDVALIDITY and last UID. A partial age-limited first import also remembers its original date and upper bound until that folder's first listing finishes. A UIDVALIDITY change restarts the listing for that folder. There is no persistent thread index or list of previously seen message UIDs.

Server deletions, moves out of the selected folders and flag-only changes do not generate deletion events. An existing item can therefore remain in Syna after all its messages leave the selection. If another reply arrives, the next upsert reflects the messages still available. The estimate counts eligible messages per folder before grouping and deduplication.

## Tests

Run `uv run pytest -q` from `connectors/imap`. The integration tests use GreenMail on a loopback port and skip when Docker is unavailable. The session stops the named container `syna-test-i15` at teardown and reuses it on subsequent runs.
