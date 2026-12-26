---
title: Google Drive connector
nav: Google Drive
description: Import Google Docs, Sheets, Slides and text files from chosen Drive folders and shared drives, read only, kept up to date through the Drive change log.
---

The Google Drive connector imports Google Docs, Sheets, Slides and text files from chosen Google Drive folders and shared drives, with everything inside them, and keeps them up to date through the Drive change log. The text of PDF and Word files is imported too. Excel and PowerPoint files are imported by name, folder and link so they can be found. The connector only reads: it asks for read-only access and offers no actions. For the setup steps and rules shared by all connections, see the [overview](index.md).

## What it needs

Choose one of two sign-in methods in the connection (Sign-in method, `auth`). Both start in the Google Cloud console, in a project of your organization:

1. Select or create a project.
2. Open APIs & Services, Library, search for Google Drive API and choose Enable.

The connector uses one scope, `https://www.googleapis.com/auth/drive.readonly`.

### Service account (shared connections)

This suits a connection an admin sets up for a team. Syna reads what is shared with a dedicated Google account that belongs to no person.

1. Open IAM & Admin, Service accounts, Create service account. A name such as `syna-reader` is enough. It needs no role in the project.
2. Open the account, Keys, Add key, Create new key, JSON. A file is downloaded. If the console refuses, an organization policy (`iam.disableServiceAccountKeyCreation`) blocks keys: ask your Google Cloud administrator.
3. In the connection, choose the sign-in method `service_account` and paste the whole content of the file as the service account key (`service_account_json`).
4. In Google Drive, share each folder to import with the email of the service account (`syna-reader@<project>.iam.gserviceaccount.com`, also in the file as `client_email`) as Viewer. For a shared drive, add that email as a member with the Viewer role.

To read as a person of your Google Workspace domain instead (for example to import a folder that only that person can see), a Workspace super admin sets up domain-wide delegation. In the Admin console, go to Security, Access and data control, API controls, Manage domain wide delegation, Add new. Enter the client ID of the service account (`client_id` in the file) and the scope `https://www.googleapis.com/auth/drive.readonly`. Then fill Act as user (`impersonate`) with the email of that person.

### OAuth (personal connections)

This suits a person connecting their own Drive. Until a guided sign-in exists, the refresh token is obtained once by hand:

1. Open Google Auth Platform (APIs & Services, OAuth consent screen). Set the audience to Internal for a Google Workspace domain. An External app must be published, because while it is in Testing Google expires its authorizations after 7 days. Under Data access, add the scope `https://www.googleapis.com/auth/drive.readonly`.
2. Open Credentials, Create credentials, OAuth client ID, type Web application, and add `https://developers.google.com/oauthplayground` as an authorized redirect URI. Copy the client ID and the client secret.
3. Open the OAuth 2.0 Playground at `https://developers.google.com/oauthplayground`, choose the settings gear, tick Use your own OAuth credentials and enter the client ID and secret. In step 1 enter the scope `https://www.googleapis.com/auth/drive.readonly`, choose Authorize APIs and sign in with the Google account to import from. In step 2 choose Exchange authorization code for tokens and copy the refresh token.
4. In the connection, choose the sign-in method `oauth` and fill the OAuth client ID (`client_id`), the OAuth client secret (`client_secret`) and the refresh token (`refresh_token`).

### When the check fails

The check explains what to fix. For example:

- the Google Drive API is not enabled in the project of the credentials;
- a folder does not exist or is not shared with the service account (the message gives the email to share it with);
- the authorization was revoked or expired, or domain-wide delegation is missing (the message gives the client ID and the scope to add).

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Folders and shared drives (`folders`) | none | Folders and shared drives to import, as addresses copied from the browser or as IDs. The setup lists the shared drives and the top-level and shared folders the credentials can see. |
| Google Docs (`google_docs`) | on | Exported as Markdown. Embedded images are left out. |
| Google Sheets (`google_sheets`) | on | The first sheet, exported as CSV text. |
| Google Slides (`google_slides`) | on | The text of the slides. |
| Text and Markdown files (`text_files`) | on | Uploaded `.txt`, `.md` and `.csv` files. |
| PDF and Office files (`other_files`) | on | The text of PDF and Word (`.docx`) files. Excel and PowerPoint files by name and link only. |
| Restricted content (`restricted_content`) | `skip` | `skip` or `import`. See below. |

The sign-in fields are Sign-in method (`auth`), Act as user (`impersonate`) and OAuth client ID (`client_id`), with the secrets `service_account_json`, `client_secret` and `refresh_token`.

## What is imported

Every file becomes a `document` item whose identifier is the Drive file id, so renaming or moving a file within the scope keeps it the same item. The item has:

- the file name as title and the text as body;
- the link to open it in Google Drive;
- the owner as author (the last editor for shared drive files, which have no owner);
- the creation and modification times;
- in its metadata, the MIME type, the folder path from the chosen folder (`Handbook / Policies`), the owner and the last editor.

Bodies are cut at 200,000 characters with a note saying so, and `content` in the metadata says `truncated`. A file Google refuses to export because it is larger than 10 MB, or whose owner forbids downloading and copying, is imported by name and link with a body that says why (`too_large`, `not_allowed`). Images, videos, shortcuts and other files are not imported.

The text of PDF and Word files is read by the same reader as the files uploaded to Syna, with the same limits: 20 MB, 1,000 pages and 60 seconds for each file. A file Syna cannot read is never left out in silence: it is imported by name and link, its body says why, and `content` in the metadata carries the reason. This happens with a file that is protected by a password, damaged, too large, too slow to read, or without text, such as a scan. The next change of the file makes Syna try again. Excel and PowerPoint files, and Word files in the old `.doc` format, are imported by name and link (`not_imported`, or `unsupported` for `.doc`).

## Restricted content

Google Drive gives everyone who can open a folder access to everything inside it, with one exception: a folder with limited access (`inheritedPermissionsDisabled` in the Drive API), which only its direct members can open. The connector uses that rule, which Drive reports with every folder at no extra cost:

> A file is restricted when a folder between it and the folder or shared drive chosen in the connection has limited access.

Such a file is visible to fewer people than the chosen folder, so the setting Restricted content decides what Syna does with it:

- `skip` (default): it is not imported, and it is removed from Syna when its folder becomes limited.
- `import`: it is imported and marked as restricted, so Syna stores it at the highest confidentiality level of the workspace. When the limit is lifted, the file stays at that level until a person accepts or keeps it (see [restricted content](index.md#restricted-content)).

The audience of the chosen folder itself is the one the connection declares in Syna. A limit on that folder does not mark its files. Sharing a single file with more people than its folder does not change anything, since it never narrows the audience.

## How syncs work

The first sync records the position of the Drive change log, then lists the chosen folders page by page, saving its position after each page, and once a minute while it reads long files. Later syncs read the change log (one per shared drive involved, plus one for My Drive) and save their position after each page of changes:

- A changed file is read again.
- A trashed or deleted file, a file moved out of the chosen folders, or a file type turned off is removed.
- A folder that is renamed, moved, given or relieved of limited access is listed again, so that the path and the restricted mark of everything inside it stay right. A folder trashed or moved out of scope removes everything inside it.

To recognize those folder changes, the saved position holds a short fingerprint of each folder in scope. Adding a folder to the connection lists that folder alone. A folder the credentials can no longer open is reported without blocking the others.

PDF and Word files that an earlier version of Syna imported by name get their text at the first sync after the update, without a full import: Syna lists the folders once more and downloads those files only.

Importing many files does not start as many calls to the AI model: see [Large imports](../admin/automation-limits.md#large-imports).

## Real-time updates

There are none. Changes arrive at the sync interval of the connection. Drive notifications only say that something changed and expire after at most a week, so the connector does not use them.

## Deletions

Trashed or deleted files, files moved out of the chosen folders and files of a type you turned off are removed by the next sync that reads the change log. When access to a whole folder is lost (rather than the folder being trashed), what it contained is removed by the next full sync.

## Limits

- No real-time updates.
- The text of Excel, PowerPoint and `.doc` files is not imported. They are found by name, folder and link.
- Scanned documents have no text to read: Syna does not recognize the words in an image.
- Only the first sheet of a spreadsheet is exported.
- Bodies are cut at 200,000 characters, and Google files larger than 10 MB, PDF and Word files larger than 20 MB, and files whose owner forbids downloading are imported by name and link only.
- When access to a whole folder is lost, what it contained is removed by the next full sync. The same holds when a shared drive is renamed: paths change at the next full sync.
- A file changed outside the chosen folders in My Drive produces a harmless removal event, since the change log does not say where a file was before.
- Rate limit answers from Google are waited out (1, 2, then 4 seconds) and then the sync resumes later on its own. An API that is not enabled, a revoked authorization or a missing delegation stops the connection in `error` with a message that says what to fix.
