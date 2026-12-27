---
title: Pages
description: Write pages together, cite what you know, choose who can read them, lock or print them, and get back earlier versions or deleted pages.
---

A page is where people write what a team knows: a decision, a process, the state of a project. Pages live in a tree inside a project, several people can edit the same page at once, and every page is also part of the memory, so search and Ask Syna find it like anything else.

Under a project in the sidebar you find its tree: pages, databases and whiteboards.

| Kind | What it holds |
| --- | --- |
| Page | Text in blocks: headings, lists, tables, callouts, images, video, audio, files, citations and mentions, laid out in columns or tabs if you like. It can show a whiteboard, a view of a database or a page of the web. |
| Database | Rows with typed properties and saved views. See [Databases](databases.md). |
| Row | One row of a database. It has a body like a page. |
| Whiteboard | A canvas, at the top of the project or under a page, as a leaf of the tree. See [Whiteboards](whiteboards.md). |

The project's **Overview** tab shows what changed in the last seven days, with who changed it, and then everything at the top of the project in one list. A whiteboard shows what it looks like, and a page says its level only when it differs from the project's. **New**, beside the project's name, starts anything: a page, a database, a whiteboard, a page from a template, a private page, an HTML page or an import.

### A page as the home of a project

An admin of the project can make it open on a page or a database instead of the overview: open it and choose **Use as the project’s home** in its **…** menu. The page then has a tab of its own, **Home**, and **Overview** stays next to it. People who cannot read that page still open the project on the overview and are not told about it. Choose **Stop using as the project’s home** to go back.

## Who can read and edit a page

Every page has a confidentiality level. You can open a page when you can reach its project and your clearance is at or above the page's level. What you can do then depends on your role:

- Viewers read the page. They receive the live document but cannot change it.
- Editors create, edit, rename, move and delete pages, and change their level within their own clearance.
- Admins can also delete trashed pages for good.

A page you cannot open does not appear anywhere for you: not in the tree, not in breadcrumbs, not in search. See [Access](../concepts/access.md).

## Create a page

Create a page at the root of a project or under another page. A new page takes the level of its parent, or the default level of the project when it is at the root. You can choose another level, as long as it is within your clearance and not below the parent's.

A page can never be less confidential than its parent. Moving a page under a more confidential parent raises it to that level, and raising a page raises every page below it that would otherwise fall under it.

You can move a page with everything under it to another place in the same project, or to another project of the same workspace if you are an editor there too. At most 3,000 pages change project together, the rows of databases included: a larger branch is refused before anything moves, so move the pages in it on their own, a few at a time. A database with more rows than that stays in its project. The same limit holds for every page at the top level of a project you merge into another: move some of the pages in it to the top level first. The limit does not hold when you undo a move. Syna refuses to move, delete or restore a page when something under it is a page you cannot open, and the refusal does not say what or how many.

### Page templates

**New page from template** opens a gallery with the templates that come with Syna, those shared in the workspace and **Yours**. Choose one, look at its preview and pick where to create the page.

To make one, open the menu of a page and choose **Save as template**. Keep the text and the structure, or only the headings and blocks, and decide who finds it: only you, or the workspace members who can read the original page. Checklist items start unticked; mentions of people, embedded content and attachments are left out.

A saved template can be used in every project of the workspace where you can write, at its level or higher. What belongs to its own project, such as mentions of other pages and citations, is left out there. Some templates stay in the project they come from: those of a private project, of a page with its own readers, and of a page that holds an answer from Ask Syna or restricted content.

To rename or delete a template, choose it in the gallery and open its **…** menu. The person who saved it and the admins of its project can do it. Deleting it leaves the pages made from it as they are.

Databases have [row templates](databases.md#row-templates), and a whole project can be [saved as a template](../admin/projects-and-levels.md#project-templates) too.

## Give a page an icon

Point at the space above the title and choose **Add icon**, or choose **Add icon** (**Change icon** once there is one) in the page's **…** menu. The picker has every standard emoji, with a search, categories, the icons you used recently, a few suggestions and **Random**; **Remove** takes the icon away. A database gets one from its **…** menu. The icon is shown wherever the page is named: in the sidebar, tabs, links, mentions, search and the palette.

## Write together

Everyone who opens a page joins the same live session and sees the others' changes as they type, with their cursors. Undo and redo take back your own changes of this session, never another person's: ⌘Z and ⇧⌘Z on a Mac, Ctrl+Z and Ctrl+Shift+Z or Ctrl+Y elsewhere. A page holds up to 16 MB of content, and a single change is limited to 4 MB. An operator can change both limits (`SYNA_REALTIME_MAX_DOCUMENT_BYTES` and `SYNA_REALTIME_MAX_UPDATE_BYTES`).

The text of a page reaches the memory a few seconds after an edit. A change of level, project or trash state reaches it at once, so search never shows a page to someone who no longer has access to it.

## Blocks, columns and the "/" menu

Type `/` on an empty line for the blocks you can add: headings, lists, quotes, code, tables, images, video, audio, files, callouts (a note, a decision or a warning), the [blocks described below](#more-blocks), and the blocks that show something kept elsewhere:

- **Whiteboard** creates a new whiteboard nested under this page and shows it here; **Existing whiteboard…** shows one you can open.
- **Database – inline** creates a new database inside this page, as a table; **Linked view of a database…** shows a view of a database kept elsewhere. See [Databases](databases.md#a-database-inside-a-page).

Such a block holds only the id of what it shows: nothing of the target is copied into the page. Each reader sees it with their own access, and a reader who cannot open it sees "Restricted".

**Snippets**: a text you write often, kept with a name. Type `/` and part of the name to insert it, here or in a message. Yours are in **Settings, General**, **Snippets**: only you see them, and they belong to that workspace. Owners and admins also keep snippets for everyone there. The text is written with the same editor as a message, plus titles and lists to tick; in a message a title becomes bold. Changing a snippet does not touch what was already inserted. Agents list and save them with `list_snippets` and `save_snippet`; a token limited to some projects reaches only those of the workspace.

**Columns**: drag a block by its handle and drop it at the left or right edge of another block to put them side by side, or choose **2 columns** up to **5 columns** in the `/` menu. Drag the edge between columns to resize them. Columns are layout only: search, exports, agents and public links read their blocks in order, and on a phone they stack.

The handle of a block also opens **Turn into**, **Duplicate** and **Delete**. In the page's **…** menu, **Width** under **How this page opens** makes a page **Wide** or **Narrow**.

A checklist copied from Notion or another tool as text, with `[ ]` and `[x]` in front of each item, becomes checkboxes when you paste it.

### Change a text with the model

When the workspace has a model, select some text and choose **Assistant**, or press Ctrl+J (⌘J on a Mac): summarise, continue, make it shorter, longer, clearer, more formal, friendlier or more direct, correct it, translate it into English, Italian, French, German, Spanish or Portuguese, or turn it into a list or a table. For anything else, write what you want in the field at the top. You see the proposal before you apply it. A page above the [external processing limit](../admin/models-and-usage.md#the-external-processing-ceiling) is not sent.

## More blocks

| In the `/` menu | What it does |
| --- | --- |
| **Table of contents** | Lists the headings of the page. Click one to go to it, even inside a tab. |
| **Path of the page** | Shows the pages above this one, each a link. |
| **Formula** | A formula written in LaTeX. **Enter** finishes it, **Shift+Enter** starts a new line. |
| **Tabs** | Blocks one tab at a time. **Add a tab** adds one; the menu of a tab has **Rename**, **Move left**, **Move right** and **Delete tab**. Each reader chooses their own tab, and search and agents read them all. |
| **Video**, **Audio** | Upload a file and play it in the page, up to 25 MB by default (`SYNA_UPLOAD_MAX_MB`). |
| **Embed a link** | Shows a page of YouTube, Vimeo, Loom, Figma, Google Drive, Google Docs or Google Maps inside the page. |
| **Link preview** | A card with the title, description and a small picture of a web page. |
| **Button** | Does one thing when pressed. |

**Links to the web.** Paste a whole link, starting with `https://`. A link from a site that **Embed a link** does not know becomes a card. If the site cannot be read, or the workspace turned link previews off, the card shows the address without title or picture.

**Buttons.** Set the **Text** and what happens **When pressed**: **Open a link**, **Add a row to a database** or **Run an automation**. A row button adds an empty row and opens it; if the database has row templates, you can pick one under **Template**. An automation button runs only for someone who can manage that automation. Change a button later with the pencil beside it.

A project template keeps buttons. A button that adds a row then adds it to the copy of the database; it is left out if the database or its row template is not part of the template.

Agents read and write these blocks too, through the [agent server](../develop/agent-server.md).

### Synced blocks

A synced block is a short titled list kept once and shown on several pages, such as the status of a launch or the address of the office. Choose **New synced block** in the `/` menu to make one, **Synced block** to show one that exists, or select some blocks of text and press **Sync these blocks**. The page where it is made is its original.

- Whoever can read the original reads the block, on any page that shows it. Anyone else sees a placeholder there, with no title.
- Whoever can edit the original can change the block, from any page that shows it, and the change shows everywhere. While the original is [locked](#lock-a-page) the block stays as it is.
- The block's menu lists its earlier versions and the pages that show it, among those you can open.
- **Unsync here** turns the block into ordinary text of the page. It is refused when more people read that page than the original, when the page is in another project, and when it is published.
- A public link, a site and an export show a page without the content of its synced blocks. Search and Ask Syna do not read it either: keep there what is worth repeating, not what must be found. Agents read it with `get_synced_block` and change it with `update_synced_block`.

An instance can turn synced blocks off with `SYNA_SYNCED_BLOCKS_ENABLED=false`. The blocks already in pages are kept, and come back when it is on again.

## Dates and reminders

Type `@` and then a date: `today`, `tomorrow`, `fri 14:30`, `tomorrow at 9`, `24/12` (day first) or `2026-12-24`. The words also work in Italian. Choose it under **Dates** to put it in the text.

A date with a time in the future can also be picked as **Reminds you**: you get a notification when it comes, if you can still read the page. Click a date to change its day or time, or to switch **Remind me** on or off. Changing or deleting the date changes or cancels the reminder. An agent can set a reminder for another person, when asked to.

## Cite a source and link a page

Inside the text you can insert two kinds of reference:

- A **citation** of a memory item: an imported ticket, a file, a fact, a note, or another page as it appears in the memory.
- A **page link**: a link to another page.

Type `@`, choose **Cite a memory** or **Link a page**, and pick the target by its title. The menu only offers what you can read. To point a person to a page, mention them in a comment on it: see [Comments](comments.md).

Type `@` and a name to write the name of a person in the text. Whoever manages the workspace can also [mention someone who has not joined yet](comments.md#mention-someone-who-has-not-joined-yet).

A reference stores only the id of its target, never its title or an excerpt. What each reader sees is decided when they open the page:

| Target | What the reader sees |
| --- | --- |
| The reader can read it | The title and a link to it. |
| In the trash, and the reader could read it | A placeholder that says it was deleted. |
| The reader cannot read it | Nothing: the reference is left out of the text they receive. |

A page with a reference left out for you opens read only, also if you can edit its project. A target you cannot read looks exactly like one that does not exist. This is deliberate: see [Trust rules](../concepts/trust-rules.md).

When you edit a page, Syna also tells you how many of the page's readers can read each cited item. If that number is lower than the number of people who can read the page, some readers will not see your source. Consider citing something they can read, or raising the level of the page.

### Backlinks

Each page and each memory item shows the pages that link to it or cite it. You only see the backlinks you can open, and hidden pages are not counted.

## Lock a page

When a page is finished, an editor can choose **Lock page** in its **…** menu, so that nobody changes it by mistake. While it is locked nobody can change its title, look or content, agents included. Comments, sharing, moving and the trash work as usual.

Any editor can choose **Unlock**, in the menu or in the line under the title that says the page is locked. A lock prevents accidents, it is not a permission. Pages and HTML pages can be locked, database rows cannot.

## Print or save as PDF

Choose **Print or save as PDF** in the page's **…** menu. Your browser's print window opens with the page alone on white paper; choose PDF there to get a file. Every tab is printed, and closed toggles stay closed. HTML pages do not have this option.

## See who opened a page

Editors can choose **Who has seen it** in the page's **…** menu: how many people opened the page, how many visits, and when each person was last there. Coming back within half an hour counts as the same visit. Agents and public links are not counted, and the list shows the 200 most recent people. Personal workspaces do not have it.

## Change the level of a page

Raising a level narrows who can read the page and happens at once, with the pages below it raised too.

Lowering a level widens the audience, so it needs an explicit confirmation. Before you confirm, you can preview the change: Syna lists the project members who would gain access and those who would lose it, and tells you how many pages below would be raised. Every lowering is recorded in the audit log with the number of people who gained access. You cannot lower a page below its parent.

If the page is published through a public link, raising it hides it from the link and lowering it does not widen the link. See [Public links](../admin/public-links.md) and [Projects and levels](../admin/projects-and-levels.md).

## Get back an earlier version

Syna keeps revisions of doc pages and rows:

- **Kept automatically**: while a page is being edited, the state it replaces is kept at most every 10 minutes.
- **Saved version**: choose **Save a version** at any time, with an optional name of up to 120 characters ("Approved by legal").
- **Restore this version**: what the page says now stays in the list, and the restore is recorded as a new version.

Restoring never loses work: the current content is kept as a revision first. If the revision was made while the page was more confidential, the page goes back to that level before the content comes back, so old content never reaches more people than could read it then. The list of revisions leaves out, without a trace, those kept while the page was above your clearance.

A page has a size limit (16 MiB of stored document unless the operator changed `SYNA_REALTIME_MAX_DOCUMENT_BYTES`), and a restore that would take the page past it is refused with "This version is too large to restore". Nothing changes on the page; copy what you need from the version's preview instead.

## Delete and restore

Deleting a page moves it to the trash of its project with everything under it. It stays there for 30 days (the operator can change this with `SYNA_TRASH_RETENTION_DAYS`), then it is deleted for good.

- Editors can see the trash and restore a page with the pages that were deleted with it. A page whose parent is still in the trash comes back at the root of the project.
- Admins can delete a trashed page for good before the 30 days are over.

While a page is in the trash it is hidden from search and Ask Syna. Pages that cite or mention it show a placeholder to readers who could read it; for everyone else the reference is left out.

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
| `PUT /pages/{page_id}/lock` | Lock or unlock a page (`locked`). |
| `GET /pages/{page_id}/visits` | Who opened the page, for editors. |
| `GET /pages/{page_id}/revisions` | Revisions, newest first. |
| `POST /pages/{page_id}/revisions` | Save a version with an optional `label`. |

`PUT /pages/{page_id}/content` takes the `base_version` you read. If the page changed since, nothing is written and the answer is `409`: read the page again before writing.
