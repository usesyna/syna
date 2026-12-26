# Syna Google Drive connector

Imports Google Docs, Sheets, Slides and text files from chosen Google Drive folders and shared drives, with everything inside them, and keeps them up to date through the Drive change log. PDF and Office files are imported by name, folder and link so they can be found. The connector only reads: it asks for read-only access and offers no actions.

## Signing in

Choose one of two methods in the connection. Both start in the [Google Cloud console](https://console.cloud.google.com), in a project of your organization:

1. Select or create a project.
2. Open APIs & Services, Library, search for **Google Drive API** and choose **Enable**.

### Service account (shared connections)

Suited to a connection an admin sets up for a team: Syna reads what is shared with a dedicated Google account that belongs to no person.

1. Open IAM & Admin, Service accounts, **Create service account**. A name such as `syna-reader` is enough; it needs no role in the project.
2. Open the account, Keys, **Add key**, **Create new key**, JSON. A file is downloaded. If the console refuses, an organization policy (`iam.disableServiceAccountKeyCreation`) blocks keys: ask your Google Cloud administrator.
3. In the connection, choose the sign-in method `service_account` and paste the whole content of the file as the service account key.
4. In Google Drive, share each folder to import with the email of the service account (`syna-reader@<project>.iam.gserviceaccount.com`, also in the file as `client_email`) as **Viewer**. For a shared drive, add that email as a member with the **Viewer** role.

To read as a person of your Google Workspace domain instead (for example to import a folder that only that person can see), a Workspace super admin sets up domain-wide delegation: in the [Admin console](https://admin.google.com), Security, Access and data control, API controls, **Manage domain wide delegation**, **Add new**, with the client ID of the service account (`client_id` in the file) and the scope `https://www.googleapis.com/auth/drive.readonly`. Then fill "Act as user" with the email of that person.

### OAuth (personal connections)

Suited to a person connecting their own Drive. A guided "Connect with Google" button will fill the refresh token later; until then it is obtained once by hand:

1. Open Google Auth Platform (APIs & Services, OAuth consent screen). Set the audience to **Internal** for a Google Workspace domain. An **External** app must be published: while it is in Testing, Google expires its authorizations after 7 days. Under Data access, add the scope `https://www.googleapis.com/auth/drive.readonly`.
2. Open Credentials, **Create credentials**, OAuth client ID, type **Web application**, and add `https://developers.google.com/oauthplayground` as an authorized redirect URI. Copy the client ID and the client secret.
3. Open the [OAuth 2.0 Playground](https://developers.google.com/oauthplayground), choose the settings gear, tick **Use your own OAuth credentials** and enter the client ID and secret. In step 1 enter the scope `https://www.googleapis.com/auth/drive.readonly`, choose **Authorize APIs** and sign in with the Google account to import from. In step 2 choose **Exchange authorization code for tokens** and copy the refresh token.
4. In the connection, choose the sign-in method `oauth` and fill the OAuth client ID, the client secret and the refresh token.

### When the check fails

The check explains what to fix, for example:

- the Google Drive API is not enabled in the project of the credentials;
- a folder does not exist or is not shared with the service account (the message gives the email to share it with);
- the authorization was revoked or expired, or domain-wide delegation is missing (the message gives the client ID and the scope to add).

## Settings

| Setting                   | Default | Meaning                                                                                                   |
| ------------------------- | ------- | --------------------------------------------------------------------------------------------------------- |
| Folders and shared drives | none    | Folders and shared drives to import, as addresses copied from the browser or as IDs. The setup lists the shared drives and the top-level and shared folders the credentials can see. |
| Google Docs               | on      | Exported as Markdown. Embedded images are left out.                                                       |
| Google Sheets             | on      | The first sheet, exported as CSV text.                                                                    |
| Google Slides             | on      | The text of the slides.                                                                                   |
| Text and Markdown files   | on      | Uploaded `.txt`, `.md` and `.csv` files.                                                                  |
| PDF and Office files      | on      | The text of PDF and Word files; Excel and PowerPoint by name and link.                                    |
| Restricted content        | `skip`  | See below.                                                                                                |

## What is imported

Every file becomes a `document` item whose identifier is the Drive file id, so renaming or moving a file within the scope keeps it the same item. The item has the file name as title, the text as body, the link to open it in Google Drive, the owner as author (the last editor for shared drive files, which have no owner), the creation and modification times, and in its metadata the MIME type, the folder path from the chosen folder (`Handbook / Policies`), the owner and the last editor.

Bodies are cut at 200,000 characters with a note saying so, and `content` in the metadata says `truncated`. A file Google refuses to export because it is larger than 10 MB, or whose owner forbids downloading and copying, is imported by name and link with a body that says why (`too_large`, `not_allowed`). Images, videos, shortcuts and other files are not imported.

PDF and Word files are downloaded and read through `ctx.files`, the reader of Syna, within its limits. A file it cannot read is imported by name and link with a body that says why.

## Restricted content

Google Drive gives everyone who can open a folder access to everything inside it, with one exception: a folder with **limited access** (`inheritedPermissionsDisabled` in the Drive API), which only its direct members can open. The connector uses that rule, which Drive reports with every folder at no extra cost:

> A file is restricted when a folder between it and the folder or shared drive chosen in the connection has limited access.

Such a file is visible to fewer people than the chosen folder, so it is handled like restricted content in other connectors:

- `skip` (default): it is not imported, and removed from Syna when its folder becomes limited.
- `import`: it is imported and marked as restricted, so that Syna stores it at the highest confidentiality level of the workspace. When the limit is lifted, the file is imported again without the mark.

The audience of the chosen folder itself is the one the connection declares in Syna; a limit on that folder does not mark its files. Sharing a single file with more people than its folder does not change anything, since it never narrows the audience.

## Syncs and deletions

The first sync records the position of the Drive change log, then lists the chosen folders page by page, saving its position after each page. Later syncs read the change log (one per shared drive involved, plus one for My Drive) and save their position after each page of changes:

- a changed file is read again; a trashed or deleted file, a file moved out of the chosen folders, or a file type turned off is removed;
- a folder that is renamed, moved, given or relieved of limited access is listed again so that the path and the restricted mark of everything inside it stay right; a folder trashed or moved out of scope removes everything inside it.

To recognize those folder changes, the saved position holds a short fingerprint of each folder in scope.

Adding a folder to the connection lists that folder alone. A folder the credentials can no longer open is reported without blocking the others.

## Limitations

- No real-time updates. Drive notifications (`changes.watch`) only say that something changed and expire after at most a week; they need a channel created and renewed by Syna and a sync started on demand, which the connector SDK does not offer yet. Changes arrive at the sync interval of the connection.
- The text of Excel, PowerPoint and `.doc` files is not imported, and neither is that of scanned documents.
- Only the first sheet of a spreadsheet is exported.
- When access to a whole folder is lost (rather than the folder being trashed), what it contained is removed by the next full sync. The same holds when a shared drive is renamed: paths change at the next full sync.
- A file changed outside the chosen folders in My Drive produces a harmless removal event, since the change log does not say where a file was before.

## Tests

From the repository root:

```bash
uv run --package syna-connector-google-drive pytest connectors/google-drive
```
