---
title: Pages
description: Write pages together, cite what you know, choose who can read them, and get back earlier versions or deleted pages.
---

A page is where people write what a team knows: a decision, a process, the state of a project. Pages live in a tree inside a project, several people can edit the same page at once, and every page is also part of the memory, so search and Ask Syna find it like anything else.

There are three kinds of page in the tree:

| Kind | What it holds |
| --- | --- |
| `doc` | Text in blocks: headings, lists, tables, images, files, citations and mentions. |
| `database` | A table of rows with typed properties and saved views. See [Databases](databases.md). |
| `row` | One row of a database. It has a body like a doc page. |

Whiteboards are not in the page tree: they sit at the level of the project. See [Whiteboards](whiteboards.md).

## Who can read and edit a page

Every page has a confidentiality level. You can open a page when you are a member of its project with a clearance at or above the page's level. What you can do then depends on your role:

- Viewers read the page. They receive the live document but cannot change it.
- Editors create, edit, rename, move and delete pages, and change their level within their own clearance.
- Admins can also delete trashed pages for good.

A page you cannot open does not appear anywhere for you: not in the tree, not in breadcrumbs, not in search. See [Access](../concepts/access.md).

## Create a page

Create a page at the root of a project or under another page. A new page takes the level of its parent, or the default level of the project when it is at the root. You can choose another level, as long as it is within your clearance and not below the parent's.

A page can never be less confidential than its parent. Moving a page under a more confidential parent raises it to that level, and raising a page raises every page below it that would otherwise fall under it.

You can move a page with everything under it to another place in the same project, or to another project of the same workspace if you are an editor there too. Syna refuses to move, delete or restore a page when something under it is a page you cannot open, and the refusal does not say what or how many.

## Write together

Everyone who opens a doc page joins the same live session and sees the others' changes as they type. A page holds up to 16 MB of content, and a single change is limited to 4 MB. An operator can change both limits (`SYNA_REALTIME_MAX_DOCUMENT_BYTES` and `SYNA_REALTIME_MAX_UPDATE_BYTES`).

The text of a page reaches the memory a few seconds after an edit. A change of level, project or trash state reaches it at once, so search never shows a page to someone who no longer has access to it.

## Cite a source and link a page

Inside the text you can insert three kinds of reference:

- A **citation** of a memory item: an imported ticket, a file, a fact, a note, or another page as it appears in the memory.
- A **page mention**: a link to another page.
- A **person mention**: a person you want to point to. Mentions do not send notifications: Syna has no notifications yet.

To insert a citation or a page mention, pick the target by its title. The picker only offers what you can read.

A reference stores only the id of its target, never its title or an excerpt. What each reader sees is decided when they open the page:

| State | What the reader sees |
| --- | --- |
| `available` | The title and a link to the target. |
| `restricted` | A placeholder with no title. The reader cannot read the target, or it does not exist. |
| `removed` | A placeholder. The target is in the trash, and the reader could read it. |

A reader cannot tell a restricted target from one that does not exist. This is deliberate: see [Trust rules](../concepts/trust-rules.md).

When you edit a page, Syna also tells you how many of the page's readers can read each cited item. If that number is lower than the number of people who can read the page, some readers will see a placeholder instead of your source. Consider citing something they can read, or raising the level of the page.

### Backlinks

Each page and each memory item shows the pages that link to it or cite it. You only see the backlinks you can open, and hidden pages are not counted.

## Change the level of a page

Raising a level narrows who can read the page and happens at once, with the pages below it raised too.

Lowering a level widens the audience, so it needs an explicit confirmation. Before you confirm, you can preview the change: Syna lists the project members who would gain access and those who would lose it, and tells you how many pages below would be raised. Every lowering is recorded in the audit log with the number of people who gained access. You cannot lower a page below its parent.

If the page is published through a public link, raising it hides it from the link and lowering it does not widen the link. See [Public links](../admin/public-links.md) and [Projects and levels](../admin/projects-and-levels.md).

## Get back an earlier version

Syna keeps revisions of doc pages and rows:

- **Automatic revisions**: while a page is being edited, the state it replaces is kept at most every 10 minutes.
- **Saved versions**: you can save a version at any time, with an optional label of up to 120 characters ("Approved by legal").
- **Restore revisions**: restoring an earlier revision records the restore as a new revision.

Restoring never loses work: the current content is kept as a revision first. If the revision was made while the page was more confidential, the page goes back to that level before the content comes back, so old content never reaches more people than could read it then. The list of revisions leaves out, without a trace, those kept while the page was above your clearance.

## Delete and restore

Deleting a page moves it to the trash of its project with everything under it. It stays there for 30 days (the operator can change this with `SYNA_TRASH_RETENTION_DAYS`), then it is deleted for good.

- Editors can see the trash and restore a page with the pages that were deleted with it. A page whose parent is still in the trash comes back at the root of the project.
- Admins can delete a trashed page for good before the 30 days are over.

While a page is in the trash it is hidden from search and Ask Syna. Pages that cite or mention it show the `removed` placeholder to readers who could read it, and the `restricted` placeholder to everyone else.

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md) for authentication.

| Route | What it does |
| --- | --- |
| `GET /projects/{project_id}/pages` | The root pages of a project. `GET /pages/{page_id}/children` lists the pages under one. |
| `POST /projects/{project_id}/pages` | Create a page (`title`, `kind`, `parent_id`, `level_rank`). |
| `GET /pages/{page_id}/content` | The content as plain text, and as ProseMirror JSON for a doc page. |
| `PUT /pages/{page_id}/content` | Replace the content of a doc page or a row with plain text, one paragraph per line. |
| `PUT /pages/{page_id}/level` | Change the level. `dry_run` previews it, `confirm_lowering` is required to lower it. |
| `GET /pages/{page_id}/references` | Citations and mentions, as the caller may see them. |
| `GET /pages/{page_id}/backlinks` | Pages that link to this one. |
| `GET /pages/{page_id}/revisions` | Revisions, newest first. |
| `POST /pages/{page_id}/revisions` | Save a version with an optional `label`. |

`PUT /pages/{page_id}/content` takes the `base_version` you read. If the page changed since, nothing is written and the answer is `409`: read the page again before writing.
