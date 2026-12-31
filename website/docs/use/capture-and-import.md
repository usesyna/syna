---
title: Import from Notion and Obsidian, and upload files
nav: Capture and import
description: Upload files into the memory of a project, and bring pages over from Notion or Obsidian.
---

There are three ways to bring existing material into Syna by hand:

- **Upload files** (PDFs, Word documents, notes, spreadsheets) into the memory of a project, where they become searchable.
- **Import a Notion export or an Obsidian vault**, which becomes pages.
- **Write a note** in the memory. See [Memory](memory.md#write-a-note).

Content that keeps arriving from other tools (tickets, messages, documents) comes in through connections, set up by admins. See [Connections](../admin/connections.md). Developers can also push text through the ingest API: see [API](../develop/api.md).

To keep a web page or a passage while you are doing something else, use [Captures](captures.md): a personal inbox fed by a bookmarklet, the installed app's share target, e-mail and keys for a shortcut.

## Upload files

Editors can upload files into a project. Each file becomes an item of the memory, with the original kept and downloadable.

- Up to 20 files per upload, each up to 25 MB. The operator can change the size limit with `SYNA_UPLOAD_MAX_MB`.
- Choose the level of the files. It defaults to the project's default level and must be within your clearance.
- The file follows its item: when the item's level is raised, the file is raised too; when the item goes to the trash or is deleted for good, so does the file. Downloading checks your access at the item's current level.

Files of any type are accepted and can be found by their name. Syna recognizes the type of a file from its content, not from its name, so a renamed file is still read correctly.

### Text extraction

Syna extracts the text of these files in the background, so that search and Ask Syna can use what they say:

- PDF
- Word (`.docx`)
- Markdown
- plain text
- HTML
- CSV
- scans and photos of documents (scanned PDFs, PNG, JPEG, TIFF, WebP and similar images), in Italian and English

Each file shows the state of its extraction, with the reason in plain words when there is no text:

| State | Meaning |
| --- | --- |
| `queued` | Waiting to be read. |
| `scanning` | The scanned pages are being read. Text that was written in the file is there already. |
| `done` | The text was extracted. When some scanned pages are missing, the file says how many. |
| `no_text` | No text was found, for example in a picture, or the server does not read scans. |
| `unsupported` | Syna cannot extract text from this type of file. It is still findable by name. |
| `too_large` | The file is too big, has too many pages, or is too complex to read within the limits. |
| `failed` | The file could not be read, for example because it is damaged. |

Editors can retry an extraction, for example after a failure or after the operator raised a limit.

### Scans and photos

When a PDF has pages without text, or you upload a photo of a document, Syna reads those pages by recognizing the letters in the picture. It happens on your own server, with the open source program Tesseract: nothing is sent anywhere. Pages that lie on their side, are a little crooked, grey or in shadow are straightened and cleaned first.

- **It takes a while.** A page takes a few seconds, and files are read one at a time so that the server stays quick for everyone. The file can be used meanwhile, and rules wait for the whole text.
- **It can be wrong.** A letter or a digit may be misread, above all on dirty, faded or low resolution scans. Wherever the text is used (the file, search, the sources of an answer, the review of facts) it is marked **Read from a scan**: check amounts and dates on the original. Handwriting is not read reliably.
- **Trying again never loses text.** A new try reads only the pages still missing, and if it goes worse the text read before stays. The text of a file can be read again 5 times in an hour, and one person can ask for it 60 times.
- **Everyone gets a turn.** The server reads the scans of one file at a time. Workspaces take turns, and so do the people of each, so many files of one person do not hold up those of the others.
- **Rules wait for the whole text.** Summaries, facts and labels are made once the file has been read to the end.
- **Facts taken from a scan always wait for a person** to approve them, also in projects where facts are approved by themselves.
- **Files you already had.** At night Syna goes back over the scans and photos stored before it could read them, a few hours at a time.
- **Google Drive.** A connection does not read scans: the imported file says so. Upload it to Syna to have it read.
- Photos in the HEIC format of the iPhone are stored but not read: export them as JPEG first.

Who can read the text is decided by the file as always: same project, same level, same trash.

The operator sets the extraction limits:

| Setting | Default | What it limits |
| --- | --- | --- |
| `SYNA_EXTRACT_MAX_MB` | 20 | Largest file whose text is extracted. |
| `SYNA_EXTRACT_MAX_PAGES` | 1000 | Most pages in a document. |
| `SYNA_EXTRACT_MAX_CHARS` | 1000000 | Characters of text kept per file. Longer text is cut and the file is marked as truncated. |
| `SYNA_EXTRACT_TIMEOUT_SECONDS` | 60 | Time allowed to read one file, without its scans. |
| `SYNA_SCAN_MAX_PAGES` | 200 | Scanned pages read in one file. `0` turns the reading of scans off. |
| `SYNA_SCAN_PAGE_SECONDS` | 60 | Time allowed for one scanned page. A page that takes longer is left out. |
| `SYNA_SCAN_MAX_MINUTES` | 60 | Time allowed for the scanned pages of one file. |

Once the text is in, the default rules may summarise the file and extract facts from it. See [Rules](rules.md).

## Import from Notion or Obsidian

To bring in a whole Confluence or Jira Data Center, see [Confluence and Jira Data Center](../admin/atlassian-data-center.md).

Editors can import into a project:

- a **Notion** export made with the "Markdown & CSV" format, as a ZIP file (an export split into several ZIP files inside one ZIP is accepted);
- an **Obsidian** vault, as a ZIP of the vault folder.

Syna recognizes the format from the archive.

### 1. Upload and review the analysis

Uploading the archive creates nothing yet. Syna reads it and shows you what the import would do:

- how many pages, databases and attachments it would create;
- what will be skipped, and why;
- what will be imported with a loss, such as a link kept as plain text or an embed shown as a link;
- how many people will be able to read the result;
- earlier imports of the same archive into this project. Importing again creates the pages a second time.

Before confirming, you can choose the page to import under (a doc page of the project, or the root) and the level of the imported pages. The level defaults to the parent's level, or the project's default level at the root, and the number of future readers is computed again when you change it.

An analysis that nobody confirms is cancelled after 7 days. You can also cancel it yourself.

### 2. Confirm and follow the import

Confirm to run the import in the background, and follow its progress. The import is created in one go: if it fails, nothing is left behind, and you can confirm it again. A finished import ends with a report of the pages created, what was skipped and what was degraded.

### What an archive becomes

**Notion.** Each page becomes a page, with its children under it. The trailing Notion ids are removed from titles. Links between exported pages, including `notion.so` links, become links between the new pages. A Notion database becomes a Syna [database](databases.md), and each row keeps its page.

The export holds only text, so Syna reads the type of each column from its values. A column becomes something other than text only when every filled value fits:

| What the column holds | Property |
| --- | --- |
| Links to rows of one other database in the export | Relation |
| `Yes` or `No` in every row | Checkbox |
| Dates | Date |
| Numbers | Number |
| Web addresses, email addresses | URL, Email |
| A few short values that come back, or any short values in a column named like Status, Priority, Type or Tags | Select, or multi-select |
| Anything else | Text |

Check the types after the import and change them where needed. Times written without a time zone are read in the time zone of the workspace. A database takes at most 5,000 rows and 100 columns; what is left out is listed in the analysis.

**Obsidian.** Folders become parent pages, and a CSV file becomes a database in the same way. The `title` in front matter names the page, `aliases` are extra names for wikilinks, and tags and other front matter keys appear in a small table at the top of the page. `[[Note]]`, `[[Note|alias]]` and `[[Note#Heading]]` become page links. `![[image.png]]` shows the image, `![[file.pdf]]` links to the stored file, and `![[Note]]` becomes a link to that page (reported as degraded). The `.obsidian` and `.trash` folders are not imported.

**Both.** Images and files linked from a page are stored with it, one copy per page that links them, so that each copy follows the level and trash of its page. Files nobody links to are stored too and listed at the end of the page of their folder. Links that cannot be resolved keep their text and are reported.

For safety, Syna refuses archives that are not ZIP files, are too large, or unpack suspiciously, and skips entries with unsafe paths, symbolic links or passwords.

| Setting | Default | What it limits |
| --- | --- | --- |
| `SYNA_IMPORT_MAX_MB` | 500 | Size of the archive, in megabytes. |
| `SYNA_IMPORT_MAX_FILES` | 10000 | Files and folders in the archive. |
| `SYNA_IMPORT_MAX_UNPACKED_MB` | 2000 | Total size once unpacked, in megabytes. |

### 3. Undo an import

For 7 days after it finished, an import can be undone as a whole. Everything it created moves to the trash as one batch, together with any pages created under the imported pages since. From the trash it can be restored for 30 days, like any page. See [Pages](pages.md#delete-and-restore).

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md) for the ingest API and authentication.

| Route | What it does |
| --- | --- |
| `POST /projects/{project_id}/files` | Upload files (multipart, field `files`), with an optional `level_rank`. |
| `GET /projects/{project_id}/files` | Files of the project you can read, newest first. |
| `GET /memory/items/{item_id}/file` | The file behind an item and its extraction state. |
| `POST /memory/items/{item_id}/file/extraction` | Retry the extraction. |
| `POST /projects/{project_id}/imports` | Upload an archive and get its analysis. |
| `PATCH /imports/{import_id}` | Change the parent page or the level before confirming. |
| `POST /imports/{import_id}/confirm` | Run the import. |
| `POST /imports/{import_id}/undo` | Undo a finished import. |
