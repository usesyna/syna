# Syna e-mail capture connector

A workspace capture address: a private address such as `capture+k3x9…@capture.example.com` whose mail becomes items of the connection. Each message is one item of type `email`, and the routing rules of the connection decide its project, level and audience like for any other source.

The connector itself calls nothing. Syna receives the mail through the inbound webhook of a mail provider, or by polling a mailbox over IMAP, and finds the connection by the token of the address. The instance needs `SYNA_CAPTURE_MAIL_DOMAIN` and one of the inbound sources set up (see the operator guide).

## Settings

| Field             | Meaning                                                                                          |
| ----------------- | ------------------------------------------------------------------------------------------------ |
| `allowed_senders` | Addresses, or domains written as `*@example.com`, that may send to the address; `*@*` for anyone. Empty: no sender is known. |
| `unknown_senders` | `refuse` drops mail from anyone else; `hold` keeps it at the top level of the workspace, or waiting unrouted when the connection routes, for a person to review. |

## Routing fields

| Field             | Value                                                         |
| ----------------- | ------------------------------------------------------------- |
| `sender`          | The address in `From`.                                        |
| `sender_domain`   | Its domain.                                                   |
| `sender_known`    | `true` when the sender is in the allowed list and verified by the receiving server. |
| `subject`         | The subject.                                                  |
| `recipients`      | The addresses in `To` and `Cc`.                               |
| `attachments`     | The names of the attached files.                              |
| `has_attachments` | `true` or `false`.                                            |

The author of the item is the sender, so a rule can also test it with its author condition. The text of a mail is untrusted content: it is stored and searched, never followed as instructions.
