---
title: Git repository connector
nav: Git repository
description: Import the documentation, and the source code you choose, of one branch of any Git repository reachable over HTTPS or SSH.
---

The Git repository connector imports the documentation, and the source code you choose, of one branch of a Git repository, and keeps it up to date. It works with any Git host reachable over HTTPS or SSH: GitLab, Bitbucket, Gitea, Forgejo, Azure DevOps, a self-hosted server, and GitHub too. Public repositories can be read anonymously over HTTPS.

It reads files only and has no actions. To import issues, pull requests and their conversations from GitHub, use the [GitHub connector](github.md). Both can be connected to the same repository. For the setup steps and rules shared by all connections, see the [overview](index.md).

## What it needs

For HTTPS, leave both credential fields empty for a public repository. For a private one, create a token that can only read the code of the repository and save it as Token or password (`password_or_token`). User name (`username`) can stay empty unless the host needs a specific one. The connector then sends `git`, which hosts that ignore the user name accept.

| Host | Token | User name |
| --- | --- | --- |
| GitHub | Fine-grained personal access token limited to the repository, with the Contents permission set to read. | Empty |
| GitLab | Project or group access token with the `read_repository` scope (role Reporter is enough), or a personal access token with `read_repository`. | Empty |
| GitLab, deploy token | Deploy token with the `read_repository` scope. | The user name of the deploy token |
| Bitbucket Cloud | Repository, project or workspace access token with read access to repositories. | `x-token-auth` |
| Bitbucket Cloud, API token | API token of an account, with the `read:repository:bitbucket` scope. App passwords no longer work. | `x-bitbucket-api-token-auth` |
| Bitbucket Data Center | HTTP access token with repository read permission. | Your user name |
| Gitea, Forgejo | Access token with the `read:repository` scope. | Your user name |
| Azure DevOps | Personal access token with the Code (Read) scope, for the organization of the repository. | Empty |
| Other servers | Whatever the server accepts for Git over HTTPS with basic authentication. | As the server requires |

For real-time updates, save a long random value as Webhook secret (`webhook_secret`).

## SSH deploy keys

Register a read-only deploy key on the repository and paste its complete private key into **SSH deploy key**. Use a key without a passphrase. The SSH user defaults to `git`. Use `ssh://git@host:2222/owner/repo.git` for a custom port. In scp syntax, `host:owner/repo.git` keeps the path relative to the SSH user's home directory.

Before using the deploy key for the first time, Syna pins the SSH host key for this connection, host and port. Compare the SHA256 fingerprint in the connection check with one supplied independently by the Git server administrator. The connection’s saved sync state includes the pin, so restoring a database backup preserves trust. Checks, syncs and pushes reject a changed key and report both fingerprints. If the pin is lost or the key was legitimately rotated, recreate the connection and verify the fingerprint during setup.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Repository address (`url`) | required | The HTTPS or SSH clone address, such as `https://host/owner/repo.git`, `ssh://git@host/owner/repo.git` or `git@host:owner/repo.git`. Keep HTTPS credentials in the connection secrets. |
| Branch (`branch`) | empty | Empty follows the default branch of the repository. The setup lists the branches to choose from. |
| Documentation (`documentation`) | on | Import the documentation files listed below. |
| Source code (`code`) | off | Also import the files matching the code paths. |
| Code paths (`code_paths`) | empty | Patterns of the source files to import, such as `src/**/*.py` or `*.go`. |
| Always skip (`exclude_paths`) | see below | Patterns never imported. |
| Largest file (KB) (`max_file_kb`) | 200 | Larger files are skipped. |
| Most files (`max_files`) | 2000 | At most this many files. Documentation comes first. |
| Download limit (MB) (`max_download_mb`) | 500 | Largest download of one sync. The download stops as soon as it is exceeded. |
| File link (`web_url_template`) | derived | Address of a file on the website of the host, with `{branch}` and `{path}` placeholders. |
| Visibility (`visibility`) | `connection_level` | `restricted` marks every file as restricted. See "Restricted content". |

Changing any setting is safe: the next sync imports again what remains in scope and removes what left it, so nothing stale is kept.

### Patterns

`*` matches within a folder, `**` across folders, `?` one character, and case does not matter. A pattern without `/` matches the file name in any folder, like in `.gitignore` (`*.md` finds every Markdown file). A pattern with `/` matches the path from the root of the repository (`docs/*.md` only the top level of `docs`), and a trailing `/` means everything below a folder.

Documentation (on by default) is every file matching:

```
README*  CHANGELOG*  CHANGES*  HISTORY*  CONTRIBUTING*  SECURITY*
*.md  *.mdx  *.markdown  *.rst  *.adoc  *.asciidoc
**/docs/**/*.txt  **/doc/**/*.txt
```

Source code is imported only when it is turned on and Code paths lists patterns. Nothing from the code is imported without them.

Always skip applies to both and starts with these patterns, which you can change:

```
**/node_modules/**  **/vendor/**  **/dist/**  **/build/**
*.lock  package-lock.json  pnpm-lock.yaml  go.sum  *.min.js  *.min.css  *.map  *.svg
images (*.png *.jpg *.jpeg *.gif *.webp *.ico *.bmp *.tif *.tiff), *.pdf,
archives (*.zip *.tar *.gz *.tgz *.bz2 *.xz *.7z *.rar *.jar *.war),
binaries (*.exe *.dll *.so *.dylib *.a *.o *.class *.pyc *.wasm *.bin),
fonts (*.woff *.woff2 *.ttf *.otf *.eot), media (*.mp3 *.mp4 *.mov *.avi *.wav),
*.psd  *.sqlite  *.db
```

### File link

The link of each item opens the file on the website of the host. It is derived for these hosts, and other hosts link to the repository page unless you give a template:

| Host | Link |
| --- | --- |
| github.com | `<repository>/blob/{branch}/{path}` |
| gitlab.com, and servers with `gitlab` in their name | `<repository>/-/blob/{branch}/{path}` |
| bitbucket.org | `<repository>/src/{branch}/{path}` |
| codeberg.org, and servers with `gitea`, `forgejo` or `codeberg` in their name | `<repository>/src/branch/{branch}/{path}` |
| dev.azure.com, `*.visualstudio.com` | `<repository>?path=/{path}&version=GB{branch}` |

For example, a Bitbucket Data Center server takes `https://bitbucket.example.com/projects/ACME/repos/handbook/browse/{path}?at=refs/heads/{branch}`. A template must start with `https://` and may use only the placeholders `{branch}` and `{path}`.

## What is imported

Each file is one item of type `document`. With the default settings only documentation is imported.

| Field | Value |
| --- | --- |
| Identifier | `file:` and a hash of the repository address and the file path. Stable across syncs, branches and edits. |
| Title | The first heading of a Markdown, reStructuredText or AsciiDoc file, otherwise the file name. |
| Body | A first line with the path, then the content: Markdown as it is, reStructuredText, AsciiDoc and text as plain text, source code in a fenced block tagged with its language. |
| Link | The file on the website of the host, or the repository page. |
| Metadata | `repository`, `branch`, `path`, `commit` (the commit the file was read at) and `kind` (`documentation` or `code`). |

Renaming or moving a file removes the old item and creates a new one. Symbolic links, submodules, binary files and files stored in Git LFS are never imported. Files above the size limit or beyond the file limit are skipped. Each sync writes what it skipped, with the reason and a few paths, to the Syna log, and the estimate shown before the first import says the same.

## Restricted content

A Git server does not tell whether a repository is private, so you say it. With Visibility set to `connection_level` the files take the level of the connection. Choose `restricted` for a repository only a few people may read: every file is then marked as restricted and stored at the highest confidentiality level of the workspace. There is no skip option, because the connection is the repository.

## How syncs work

Each sync asks the server for the head of the branch. If it has not moved since the last sync and the settings are the same, nothing is downloaded. Otherwise only the last commit of the branch is downloaded (a shallow, single branch fetch) into a bare repository kept in the cache folder. The list of files is compared with what the previous sync imported, and only new, changed and removed files are sent to Syna. Progress is saved every 50 files, so an interrupted sync resumes where it stopped. Force-pushed or rewritten history needs nothing special, because the comparison is between file versions, not commits. Syna downloads a missing or damaged bare repository again.

## Real-time updates

Without a webhook the repository is synced on the schedule of the connection. With one, a push to the branch is imported within seconds. Save a long random value as Webhook secret in the connection, then add a webhook on the host that sends push events to the address shown in the connection:

| Host | Where | Secret | Delivery identifier |
| --- | --- | --- | --- |
| GitHub | Repository settings, Webhooks. Content type `application/json`, event "Just the push event". | Secret field, signed in `X-Hub-Signature-256` | `X-GitHub-Delivery` |
| GitLab | Project settings, Webhooks, trigger "Push events". | Secret token field, sent in `X-Gitlab-Token` | `Idempotency-Key` |
| Bitbucket Cloud | Repository settings, Webhooks, trigger Repository: Push. | Secret field, signed in `X-Hub-Signature` | `X-Request-UUID` |
| Bitbucket Data Center | Repository settings, Webhooks, event Repository: Push. | Secret field, signed in `X-Hub-Signature` | `X-Request-Id` |
| Gitea, Forgejo, Gogs | Repository settings, Webhooks, Gitea (or Forgejo, Gogs). Content type `application/json`, push events. | Secret field, signed in `X-Gitea-Signature`, `X-Forgejo-Signature` or `X-Gogs-Signature` | `X-Gitea-Delivery` and the like |
| Azure DevOps | Project settings, Service hooks, Web Hooks, trigger "Code pushed". | Basic authentication: any user name, the webhook secret as password | A digest of the body |

Signatures are HMAC-SHA256 of the body (SHA-1 signatures are not accepted). A request without a valid signature or secret is refused. A delivery already received is ignored. When the host sends no identifier, a digest of the body stands for it. Pushes to other branches, tags and test requests are acknowledged and change nothing.

On a push, the connector compares the new head of the branch with the commit of the last completed sync and returns the files that changed, within about eight seconds and up to 100 files and 4 MB. A larger or slower push, a push received before the first sync completes, or a push received after the settings changed is acknowledged and left to the next scheduled sync, which always brings the connection to the exact state of the branch.

## Deletions

Files removed from the branch, renamed or moved, and files that fall out of the settings (a pattern changed, a limit reached), are removed from Syna by the sync that finds them, because each sync compares the branch with what was imported before.

## Limits

- Files of 200 KB, 2000 files and a 500 MB download per sync by default, all adjustable above.
- Symbolic links, submodules, binary files and Git LFS files are never imported.
- A push webhook applies up to 100 files and 4 MB within about eight seconds. Anything larger waits for the next sync.

## Security

The repository is untrusted. Its content is data, and nothing in it is ever executed or followed.

- **No checkout.** Files are never written to disk as files. The connector reads their contents from the object database as they are stored, so hooks, symbolic links, attribute filters, submodules and Git LFS have nothing to act on.
- **No foreign configuration.** System and user Git configuration are ignored, no remote is configured, and the address is passed on each command, so nothing about it is stored.
- **Transport.** Each connection enables only its configured Git transport. HTTPS verifies certificates and refuses redirects and embedded credentials. SSH tries validated IPs in order on connection failures, using the same host key for the configured name and port. A key mismatch or authentication failure stops the attempt. It disables password prompts, SSH agents, forwarding and user configuration. Local paths, remote helpers and other protocols are refused.
- **Private networks.** Before git runs, the server name is resolved and every address must be public. Loopback, private, link-local (including cloud metadata), shared and reserved ranges are refused, and the checked addresses are pinned so a second lookup cannot lead git elsewhere. Git never uses a proxy from the environment.
- **Credentials.** They reach git through a short lived private folder removed when the operation ends. They never appear on a command line, in the process list, in the environment, in the cached repository, in logs or in error messages.
- **Limits.** Every git command has a timeout (one minute to list branches, fifteen minutes to download, two minutes for local reads). A transfer slower than 1 KB/s for a minute is stopped, and the download is stopped as soon as it exceeds the download limit.

## For the operator

Install `git` and `openssh-client` wherever the API and worker run. The official backend image includes both.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNA_CONNECTOR_ALLOWED_HOSTS` | empty | Comma separated server names and address ranges that connections may reach even though they are private, for a Git server on the company network: `git.internal,10.20.0.0/16`. A name allows that server whatever it resolves to. A range allows the addresses in it. |
| `SYNA_CONNECTOR_CACHE_DIR` | `syna-connectors` in the temporary folder | Stores cached repositories and a copy of each connection’s SSH host key (`ssh-*`). Use a persistent directory owned by the Syna user and shared by the API and all workers. Production Compose mounts a shared volume at `/var/cache/syna/connectors`. |
| `SYNA_CONNECTOR_GIT_PROXY` | empty | Proxy for Git over HTTPS, for example `http://proxy.internal:3128`. Empty means git connects directly, and the proxy settings of the environment are ignored. With a proxy, the addresses checked by Syna no longer bind the connection: the proxy resolves the server name itself and becomes responsible for refusing private and internal destinations. |

A server whose certificate comes from a private certificate authority needs the standard git certificate settings in the environment where Syna runs. Syna passes them on to git.
