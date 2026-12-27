---
title: Memory
description: What the memory holds, where each item comes from, how facts are reviewed, and how pages become part of it.
---

The memory is everything Syna can search, cite and answer from. Each memory item belongs to one project, has a level, and is checked against the reader's access like any other content.

## Kinds of items

| Kind | What it is | Where it comes from |
| --- | --- | --- |
| `source` | Something that exists elsewhere or was written as is: an issue, a pull request, a message, an email, a transcript, a file, a note | Connectors, webhooks, the ingest API, file uploads, notes written by hand |
| `fact` | One short statement, linked to the items it rests on | Extracted by a rule, written by a person, or saved by an agent |
| `page` | The mirror of a page | Kept in step with the page automatically |

A note is a source item written by hand, in a project, with a level of your choice within your clearance.

## Pages are part of the memory

Every page has a mirror item with its project, level, title and plain text. It is searchable and citable like any other item, hidden while the page is in the trash and removed when the page is purged. The level, project and trash state follow the page at once; the text follows a few seconds after an edit. The rows of a database are pages too. When a database shows each person only their rows, the memory of a row keeps the same readers (see [Databases](../use/databases.md#show-each-person-only-their-rows)).

## Facts and their review

A fact carries three things:

- its **origin**: `auto` when a rule or an agent produced it, `manual` when a person wrote it;
- its **review status**: `approved`, `pending` or `rejected`;
- whether it is **verified**: confirmed by a person.

Each project chooses how automatic facts arrive:

- `auto`: they are approved at once and stay labelled as auto-extracted until someone verifies them;
- `queue`: they wait in the review inbox until an editor approves or rejects them.

Only approved facts are used by search, Ask Syna and the agent server. A fact takes the highest level of its evidence, and when a source it rests on changes, the fact is marked so that someone can check it again. See [Memory](../use/memory.md) for reviewing, verifying and reporting items.

## Citations and links

Pages cite memory items and link to other pages by id. Syna keeps track of every reference, which gives each item and page its backlinks: the pages that cite or link to it. A reader who cannot open the target gets the page without that reference, and backlinks never count what is hidden.

## Lifecycle

Deleting a page or an item moves it to the trash for 30 days (`SYNA_TRASH_RETENTION_DAYS`), then it is purged. A purge removes its search data and the facts extracted from it automatically. A page that cited a purged item shows that it was deleted to those who could have read it, and nothing to others. Deletions in a source reach Syna on the next sync, or at once through the source's webhook where the connector supports it. Removing a connection asks whether to keep or purge what it imported.
