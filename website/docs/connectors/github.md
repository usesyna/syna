---
title: GitHub connector
nav: GitHub
description: Import issues, pull requests, comments, documentation, releases and chosen source files from GitHub repositories, and create issues and comments from Syna.
---

The GitHub connector imports issues, pull requests and their conversation comments from GitHub repositories, together with their documentation, releases and, if you ask for it, source files. It keeps them up to date and can create issues and comments from Syna. It is the reference connector: [writing a connector](../develop/connectors.md) is easiest to follow next to its code. For the setup steps and rules shared by all connections, see the [overview](index.md).

To import files from a repository on another Git host, or only files, use the [Git repository connector](git.md). Both can be connected to the same repository.

## What it needs

An access token is optional. Without one the connector reads public repositories only, and GitHub allows only 60 requests per hour from an address. That is enough for a small repository but not for a large first import. The connection check says so and tells you where to add a token. Without a token the repositories cannot be listed during setup, so type them as `owner/name`.

To read private repositories or to lift the limit, create a fine-grained personal access token limited to the repositories to import, with these repository permissions:

| Permission | Level | Used for |
| --- | --- | --- |
| Metadata | Read | Always |
| Contents | Read | Files and releases |
| Issues | Read (write to use the actions) | Issues and comments |
| Pull requests | Read (write to comment on pull requests) | Pull requests and their comments |

A classic token with the `repo` scope works too. For GitHub Enterprise Server, set the API address of the connection (`api_url`) to `https://HOST/api/v3`. If that server is on a private network, the person who runs Syna must also list it in `SYNA_CONNECTOR_ALLOWED_HOSTS` (see the [overview](index.md#sources-on-a-private-network)).

The secrets of the connection are the access token (`access_token`) and, for real-time updates, the webhook secret (`webhook_secret`).

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Repositories (`repositories`) | none | Repositories to import, written as `owner/name`. |
| Issues (`issues`), Pull requests (`pull_requests`) | on | Import issues and pull requests. |
| Comments (`comments`) | on | Import their conversation. |
| Import from (`start_date`) | empty | Bounds the first sync of issues, pull requests and comments to what was updated on or after this date. Files and releases are not affected. |
| Documentation (`documentation`) | on | Import documentation files (see patterns below). |
| Source code (`code`), Source code paths (`code_paths`) | off, no paths | Import source files. Nothing is imported from code until at least one pattern is given, for example `src/**/*.py`. |
| Paths to skip (`exclude_paths`) | dependencies, builds, locks, binaries | Patterns that are never imported (see below). |
| Releases (`releases`) | on | Import published releases. |
| Branch (`branch`) | empty | Branch to read files from. Empty means the default branch of each repository. A repository without a branch of that name is read from its default branch. |
| Private repositories (`private_repositories`) | `connection_level` | What to do with private and internal repositories. See "Restricted content". |
| Largest file (`max_file_size_kb`) | 200 | Files larger than this many kilobytes are skipped. |
| Most files per repository (`max_files_per_repository`) | 2000 | At most this many files per repository, in path order. |
| API address (`api_url`) | `https://api.github.com` | Change it only for GitHub Enterprise Server. |

A connection created before documentation and releases were imported keeps what it had. Its next sync adds them, since both are on by default.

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

Code is large, changes on every commit and is rarely what people look for in Syna. Answers about how a product works come from documentation, issues and releases, and a lot of code drowns them in search results. Turn it on for the folders that explain something, such as `src/billing/**/*.py`, rather than for the whole repository.

## What is imported

| Item | Identifier | Notes |
| --- | --- | --- |
| Issue | `<repository id>#<number>` | State, labels, assignees and milestone are kept. |
| Pull request | `<repository id>#<number>` | The same, plus merged and when, draft, and the branch when a webhook sent it. |
| Comment | `<repository id>#comment-<comment id>` | Child of its issue or pull request. |
| File | `<repository id>:file:<path>` | Type `document`, or `code` for source files. One item per file. |
| Release | `<repository id>:release:<release id>` | Name, tag, notes, publication date and link. Drafts are left out. |

Identifiers use the numeric id of the repository, so renaming it on GitHub changes nothing, and files do not depend on the branch. Issues and pull requests are children of `<repository id>:repository`, files of `<repository id>:files` and releases of `<repository id>:releases`. No item has these identifiers, so deleting the three removes everything a repository left, comments included, without asking GitHub anything. Review comments attached to lines of code are not imported.

### How files become items

Markdown and MDX are kept as they are, with the front matter left out, and the title is the first heading. reStructuredText, AsciiDoc and plain text are stored as text. Source files are stored inside a fenced block that names the language guessed from the extension. Files without a heading, and all the others, are titled with their file name. The path, repository, branch and blob hash are in the metadata, and the link opens the file on GitHub at the chosen branch. The last commit that touched a file is not recorded, because GitHub gives it only through one request per file.

Binary files, files that are not valid text, files larger than `max_file_size_kb` and files beyond `max_files_per_repository` are skipped. The estimate and the run history say how many were left out and why, for example "Skipped 3 files larger than 200 KB."

## Restricted content

GitHub restricts whole repositories. The setting Private repositories (`private_repositories`) decides what happens to private and internal ones:

- `connection_level` (default): they are imported like the others, at the level of the connection.
- `restricted`: what they hold is marked as restricted, so Syna stores it at the highest confidentiality level of the workspace.
- `skip`: they are not imported. A repository that turns private later is removed from Syna.

A private repository set to `restricted` or `skip` is handled at the next sync after the setting or its visibility changes. Everything it left is removed first, and under `restricted` it is then imported again with the restriction. A repository the token can no longer read (GitHub answers 403 or 404) may have turned private, so everything it left is removed too, and the sync reports it. It comes back in full once it can be read again.

## How syncs work

A sync reads what was updated since the previous one, repository by repository, and saves its position after every page, so an interruption or a rate limit never restarts it from the beginning. A repository the token can no longer read is reported without blocking the others. The Import from date bounds the first sync.

Files follow the head of the branch. The first sync reads the tree of the head commit, in one request, or folder by folder when GitHub cuts the listing short, and downloads only the files that match. It saves its place every 25 files, so an interrupted read resumes where it stopped, on the same commit. The following syncs compare the last synchronized commit with the current head and apply the files added, modified, removed and renamed.

The files of a repository are deleted and read again in full when:

- the comparison is not possible, because the history was rewritten, the old commit is gone, or GitHub lists 300 changed files (its maximum, so the list may be incomplete);
- the branch or the patterns change;
- `documentation` or `code` is turned off, or a repository is removed from the connection (these delete its files and releases).

The file cap and the size limit apply the same way after a change. The tree of the new commit is listed and the same files are chosen as in a full read, so a file that enters the first `max_files_per_repository` in path order is imported and one that leaves them is removed. Only the files that changed or crossed the cap are downloaded. Releases are small, so every sync reads them all again.

## Real-time updates

Add a webhook in the settings of the repository or of the organization on GitHub:

| Field | Value |
| --- | --- |
| Payload URL | The address shown in the connection |
| Content type | `application/json` |
| Secret | The webhook secret saved in the connection |
| Events | Issues, Issue comments, Pull requests, Pushes, Releases, Repositories |

Every request is verified against its `X-Hub-Signature-256` signature and refused otherwise. A delivery already received (same `X-GitHub-Delivery`) is ignored.

A push to the branch in use updates the files it added, modified, removed or renamed, with the same cap and size limit as a sync, at the cost of one listing of the tree. Pushes to other branches are ignored, and so is a push to the default branch when you chose another branch. A push that cannot be applied at once, such as a forced push, is left to the next sync.

Releases are imported when published, updated when edited, and removed when deleted or turned back into drafts. When a repository is deleted or turns private under `restricted` or `skip`, everything it left (issues, pull requests, comments, files and releases) is removed immediately. Under `restricted` the next sync stores it again as restricted. A repository made public, or renamed, is picked up by the next sync. After a rename, also update the name in the connection, because events are matched by name.

## Pull requests on the rows of a database

A pull request that writes the ID of a row, such as `TASK-12`, shows on that row and can move its status. See [Pull requests of a row](../use/databases.md#pull-requests-of-a-row). It needs no other permission. The name of the branch comes only with the `Pull requests` event of the webhook: without a webhook, write the ID in the title or the description.

## Deletions

The GitHub API does not list what was deleted, so deletions arrive through the webhook. A deleted or transferred issue, a deleted comment and a deleted release are removed at once. Without a webhook they are removed by the next full sync. Files are the exception: removed files are found by comparing commits, with or without a webhook.

## Actions

| Action | Input |
| --- | --- |
| `create_issue` | `repository`, `title`, `body` (Markdown), `labels` (names of existing labels). |
| `add_comment` | `repository`, `number` of the issue or pull request, `body` (Markdown). |

Both write only to the repositories of the connection. Actions run with `POST /api/v1/connections/{id}/actions/{action}` and need the token permissions marked "write" above.

## Limits

- Without a token: 60 requests per hour from one address, and no repository list.
- Review comments on lines of code are not imported.
- At most `max_files_per_repository` files (2000 by default) and `max_file_size_kb` (200 KB) per file.
- GitHub lists at most 300 changed files in a comparison. Beyond that the files of the repository are read again in full.
