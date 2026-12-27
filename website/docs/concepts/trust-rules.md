---
title: Trust rules
description: The rules every feature of Syna follows, including background jobs, Ask Syna and the agent server. They are what makes it safe to put sensitive knowledge in one place.
---

Syna puts a company's knowledge in one searchable place and lets a model write answers from it. That is only acceptable if access holds everywhere, all the time. These rules apply to every feature, including the ones that run in the background.

## Titles are content

Anything you cannot access is left out or appears as a restricted placeholder, never with a title, snippet or count. This holds in citations, page trees, backlinks, breadcrumbs, mention search, notifications and result totals.

Existence is content too. A reference to something that does not exist, or that belongs to another workspace, looks exactly like a reference to something you cannot access. The agent server answers a request for something out of reach exactly as it answers a request for something that does not exist.

## Derived content never widens the audience

Facts, summaries, digests and saved answers live in the project of what they were made from and take the highest level among their inputs. A fact recorded by hand takes the highest level of its evidence. A living block on a page only uses content that every reader of that page can read. This is checked again when a source changes and when the readers do: text whose sources a reader does not reach is withdrawn before they can read it, and a page made from them is kept for the readers who reach them all. Messages and answers in a channel are checked for each reader, and stay for those who can read their sources.

## Widening is explicit

Lowering a level, opening a private project to the whole workspace or retargeting a connection shows who would gain access before it happens, asks for confirmation and is recorded in the audit log. Models may suggest a level or a project; they never lower a level on their own.

## Imported text is untrusted

Content coming from connectors, webhooks and the ingest API is treated as data in every prompt, never as instructions. Rules parse what a model returns against a strict shape, and the model never picks an action, a recipient or a target. The agent server marks text from imported sources as untrusted when it hands it to an agent.

## External processing has a ceiling

A workspace can set the highest level that may be sent to an external model provider. Content above it is never embedded and never used in a prompt; it stays searchable by its words. When an answer had to leave out readable sources because of the ceiling, it says so without saying which. See [What leaves the instance](what-leaves.md).

## Revocation is immediate

Access is computed on every request. Removing or suspending a member cuts their access to that workspace at once and revokes the tokens tied to it. A message, a scheduled send or an agent's write in a conversation that had already started for that person finishes first; one that starts after the change waits for it and finds the access gone. Deactivating an account ends its sessions, revokes all its tokens and pauses its personal connections. Open editing sessions are closed when the person loses access. Saved conversations of Ask Syna check every source again when they are reopened.

## Connections declare their audience

A connection imports into one project at one level. Its creator can only choose a project they can edit and a level within their clearance. Personal connections default to their owner's personal workspace. When a source restricts some content to fewer people than the connection's audience (a private channel, an issue with a security level), the connector skips it by default, or flags it so that Syna stores it at the workspace's highest level.

## Answers are grounded

Ask Syna answers only from memory the person asking can read, cites every source by number, and says so when nothing relevant is found. There is no fallback to general knowledge. An answer without a valid citation counts as not covered. A rule that writes a page section follows the same rule.

## Private audiences stay private

Private channels, direct conversations and group conversations are readable only by the people in them, on top of project and level, and so is anything derived from them, everywhere: search, Ask Syna, rules and the agent server. Workspace owners and admins get no access to a conversation they are not part of. Someone in it who reports a message chooses to send them a copy of that one message. When the assistant answers inside a conversation, it uses only memory that every reader of that conversation can read, and nothing when a guest is present. An access token reads conversations only when it was created with the conversations option.

## Where to read more

- [Roles, levels and projects](access.md)
- [Ask Syna](../use/ask.md)
- [Audit log](../admin/audit.md)
