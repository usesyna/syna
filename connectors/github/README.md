# Syna GitHub connector

Imports issues, pull requests and their conversation comments from GitHub repositories, together with their documentation, releases and, if you ask for it, source files. It keeps them up to date and can create issues and comments from Syna. It is also the reference connector: read it next to the guide in `packages/connector-sdk/README.md` when writing a new one.

## Access token

The token is optional. Without one the connector reads public repositories only, and GitHub allows just 60 requests per hour from an address, which is enough for a small repository but not for a large first import. The connection check says so and tells the admin where to add a token. Without a token the repositories cannot be listed, so type them as `owner/name`.

To read private repositories or to lift the limit, create a fine-grained personal access token limited to the repositories to import, with these repository permissions:

- Metadata: read
- Contents: read (files and releases)
- Issues: read (write to use the actions)
- Pull requests: read (write to comment on pull requests)

A classic token with the `repo` scope works too. For GitHub Enterprise Server, set the API address of the connection to `https://HOST/api/v3`.

## What is imported

| Item         | Identifier                                | Notes                                                                 |
| ------------ | ----------------------------------------- | --------------------------------------------------------------------- |
| Issue        | `<repository id>#<number>`                | State, labels, assignees and milestone are kept.                      |
| Pull request | `<repository id>#<number>`                | Same, plus merged and draft.                                          |
| Comment      | `<repository id>#comment-<comment id>`    | Child of its issue or pull request.                                   |
| File         | `<repository id>:file:<path>`             | Type `document`, or `code` for source files. One item per file.       |
| Release      | `<repository id>:release:<release id>`    | Name, tag, notes, publication date and link. Drafts are left out.     |

Identifiers use the numeric id of the repository, so renaming it on GitHub changes nothing, and files do not depend on the branch. Issues and pull requests are children of `<repository id>:repository`, files of `<repository id>:files` and releases of `<repository id>:releases`; no item has these identifiers, so deleting the three removes everything a repository left, comments included, without asking GitHub anything. Review comments attached to lines of code are not imported.

## Settings

| Setting                   | Default                          | What it does                                                                                                   |
| ------------------------- | -------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `repositories`            | none                             | Repositories to import, as `owner/name`.                                                                       |
| `issues`, `pull_requests` | on                               | Issues and pull requests.                                                                                      |
| `comments`                | on                               | Their conversation.                                                                                            |
| `start_date`              | empty                            | Bounds the first sync of issues, pull requests and comments. Files and releases are not affected.              |
| `documentation`           | on                               | Documentation files, listed below.                                                                             |
| `code`, `code_paths`      | off, no paths                    | Source files. Nothing is imported from code until at least one pattern is given, for example `src/**/*.py`.   |
| `exclude_paths`           | dependencies, builds, locks, binaries | Patterns that are always skipped, listed below.                                                           |
| `releases`                | on                               | Published releases.                                                                                            |
| `branch`                  | empty                            | Branch to read files from. Empty means the default branch of each repository.                                  |
| `private_repositories`    | `connection_level`               | `connection_level` imports private and internal repositories like the others. `restricted` marks what they hold as restricted, so Syna stores it at its highest confidentiality level. `skip` does not import them, and removes what a repository left behind when it turns private. |
| `max_file_size_kb`        | 200                              | Larger files are skipped.                                                                                      |
| `max_files_per_repository`| 2000                             | At most this many files per repository, in path order.                                                         |
| `api_url`                 | `https://api.github.com`         | Only for GitHub Enterprise Server.                                                                             |

Existing connections keep what they imported before: issues, pull requests and comments are unchanged. The next sync adds their documentation and releases, since those are on by default. Issues and pull requests imported before they had the repository as parent are read and stored again once, at the next sync of each repository (one listing of its issues, from the "Import from" date); comments are not read again. Until that sync, a repository that turns private or becomes unreadable loses its files, releases and newer issues at once, but its older issues and their comments are removed only by a sync that can still list them (`skip`), stored again as restricted (`restricted`), or not at all while the token cannot read the repository.

### Patterns

Patterns are globs matched against the path of a file inside the repository, ignoring case. `*` stays inside one folder, `**` crosses folders, and `{a,b}` offers alternatives. A pattern with no slash matches the name of a file at any depth, so `README*` finds the README of every package of a monorepo. The exclusions always win over the documentation and code patterns.

Documentation files (`documentation`):

```
README*  CHANGELOG*  CONTRIBUTING*
docs/**  doc/**  adr/**
**/*.md  **/*.mdx  **/*.rst  **/*.adoc
```

Skipped by default (`exclude_paths`), at any depth:

```
**/node_modules/**  **/vendor/**  **/dist/**  **/build/**
**/*.lock  **/package-lock.json  **/go.sum
**/*.min.{js,css}  **/*.map
images (png, jpg, jpeg, gif, webp, ico, svg, bmp, tiff, psd)
archives (pdf, zip, gz, tgz, tar, 7z, jar, war, whl)
fonts (woff, woff2, ttf, otf, eot)
media (mp3, mp4, mov, avi, wav)
compiled files (exe, dll, so, dylib, bin, class, pyc, wasm)
```

Changing the list replaces it, so keep the entries you still want.

### Why source code is off by default

Code is large, changes on every commit and is rarely what people look for in Syna: answers about how a product works come from documentation, issues and releases, and a lot of code drowns them in search results. Turn it on for the folders that explain something, such as `src/billing/**/*.py`, rather than for the whole repository.

### How files become items

Markdown and MDX are kept as they are, with the front matter left out, and the title is the first heading. reStructuredText, AsciiDoc and plain text are stored as text. Source files are stored inside a fenced block that names the language guessed from the extension. Files without a heading, and all the others, are titled with their file name. The path, repository, branch and blob hash are in the metadata, and the link opens the file on GitHub at the chosen branch. The last commit that touched a file is not recorded: GitHub gives it only through one request per file.

### Limits

Binary files, files that are not valid text, files larger than `max_file_size_kb` and files beyond `max_files_per_repository` are skipped. The estimate and the run log say how many were left out and why, for example "Skipped 3 files larger than 200 KB." A repository without a branch of the chosen name is read from its default branch, and the check, discover and estimate say so.

## How sync works

A sync reads what was updated since the previous one, repository by repository, and saves its position after every page, so an interruption or a rate limit never restarts it from the beginning. A repository the token can no longer read is reported without blocking the others. The "Import from" date bounds the first sync to what was updated on or after it.

Files follow the head of the branch. The first sync reads the tree of the head commit, in one request, or folder by folder when GitHub cuts the listing short, and downloads only the files that match; it saves its place every 25 files, so an interrupted read resumes where it stopped, on the same commit. The following syncs compare the last synchronized commit with the current head and apply the files added, modified, removed and renamed. When the comparison is not possible, because the history was rewritten, the old commit is gone or GitHub lists 300 changed files, its maximum, so the list may be incomplete, the files of the repository are deleted and read again in full. The same happens when the branch or the patterns change, and `documentation` or `code` turned off, or a repository removed from the connection, deletes its files and releases. The file cap and the size limit apply the same way after a change: the tree of the new commit is listed (one request, or folder by folder for a very large tree) and the same files are chosen as in a full read, so a file that enters the first `max_files_per_repository` in path order is imported and one that leaves them is removed. Only the files that changed or crossed the cap are downloaded. Releases are small, so every sync reads them all again.

A private repository that is set to `restricted` or `skip` is handled at the next sync after the setting or its visibility changes: everything it left is removed first, and under `restricted` it is then imported again with the restriction. A repository the token can no longer read (GitHub answers 403 or 404) may have turned private, so everything it left is removed too, and the sync reports it; it comes back in full once it can be read again.

## Real-time updates

Add a webhook in the settings of the repository or of the organization on GitHub:

- Payload URL: the address shown in the connection
- Content type: `application/json`
- Secret: the webhook secret saved in the connection
- Events: Issues, Issue comments, Pull requests, Pushes, Releases, Repositories

Every request is verified against its `X-Hub-Signature-256` signature and refused otherwise. A delivery already received (same `X-GitHub-Delivery`) is ignored.

A push to the branch in use updates the files it added, modified, removed or renamed, with the same cap and size limit as a sync, at the cost of one listing of the tree. Pushes to other branches are ignored, and so is a push to the default branch when you chose another branch. A push that cannot be applied at once, such as a forced push, is left to the next sync. Releases are imported when published, updated when edited and removed when deleted or turned back into drafts. When a repository is deleted or turns private under `restricted` or `skip`, everything it left (issues, pull requests, comments, files and releases) is removed immediately; under `restricted` the next sync stores it again as restricted. A repository made public, or renamed, is picked up by the next sync: after a rename, also update the name in the connection, because events are matched by name.

## Deletions

The GitHub API does not list what was deleted, so deletions arrive through the webhook: a deleted or transferred issue, a deleted comment and a deleted release are removed at once. Without a webhook they are removed by the next full sync. Files are the exception: removed files are found by comparing commits, with or without a webhook.

## Actions

- `create_issue`: repository, title, body, labels.
- `add_comment`: repository, number of the issue or pull request, body.

Both only write to the repositories of the connection.

## Tests

From the repository root:

```bash
uv run --package syna-connector-github pytest connectors/github
```
