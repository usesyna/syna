---
title: E-mail capture address connector
nav: E-mail capture address
description: Give a workspace a private e-mail address whose mail is kept as items and routed by rules on sender, domain, subject or attachments.
---

An E-mail capture address connection gives the workspace a private address, `capture+…@…`, on the mail domain of the instance. Each message sent to it becomes one email item of the connection, and the connection's [routing rules](index.md) choose its project, level and audience like for any other source. The instance must have capture by e-mail set up (see [installing Syna](../operate/install.md)).

## Set it up

1. In **Sources**, add an **E-mail capture address** connection. Choose the project and level for mail no rule takes, or, as an instance admin, no project at all so that unrouted mail waits for an admin.
2. In **Allowed senders**, list the addresses, or whole domains written as `*@example.com`, that may send to it, or `*@*` to accept mail from anyone who knows the address. With an empty list no sender is known, and all mail goes by **Other senders**.
3. In **Other senders**, choose what happens to the rest: **Refuse it**, or **Hold it for review**. Held mail is kept at the top level of the workspace, or waits unrouted when the connection routes, until a person decides.
4. Activate it, then copy the **Capture address** from the connection page and give it to the people or systems that should send to it. **Replace address** makes a new one; the old one stops working at once.

Mail claiming to come from an allowed sender is refused unless the receiving server verified its sender (DMARC, or SPF or DKIM for the domain of the sender); mail from other senders goes by **Other senders**. Refusals appear under **Requests received**, with the sender, a few an hour at most.

## Routing fields

Rules can test the author (the sender) and these fields:

| Field | Value |
| --- | --- |
| `sender` | The address in From |
| `sender_domain` | Its domain |
| `sender_known` | `true` when the sender is allowed and the receiving server verified it |
| `subject` | The subject |
| `recipients` | The addresses in To and Cc |
| `attachments` | The names of the attached files |
| `has_attachments` | `true` or `false` |

The attached files are named in the item, not stored. The text of a mail is untrusted content: it is kept and searched, never followed as instructions.
