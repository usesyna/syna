# Syna GitHub connector

Imports issues, pull requests and their conversation comments from GitHub repositories, keeps them up to date, and can create issues and comments from Syna. It is also the reference connector: read it next to the guide in `packages/connector-sdk/README.md` when writing a new one.

## Access token

Create a fine-grained personal access token limited to the repositories to import, with these repository permissions:

- Metadata: read
- Issues: read (write to use the actions)
- Pull requests: read (write to comment on pull requests)

A classic token with the `repo` scope works too. For GitHub Enterprise Server, set the API address of the connection to `https://HOST/api/v3`.

## What is imported

| Item         | Identifier                 | Notes                                                               |
| ------------ | -------------------------- | ------------------------------------------------------------------- |
| Issue        | `<repository id>#<number>` | State, labels, assignees and milestone are kept.                    |
| Pull request | `<repository id>#<number>` | Same, plus merged and draft.                                        |
| Comment      | `<repository id>#comment-<comment id>` | Child of its issue or pull request.                     |

Identifiers use the numeric id of the repository, so renaming it on GitHub changes nothing. Review comments attached to lines of code are not imported.

A sync reads what was updated since the previous one, repository by repository, and saves its position after every page, so an interruption or a rate limit never restarts it from the beginning. A repository the token can no longer read is reported without blocking the others. The "Import from" date bounds the first sync to what was updated on or after it.

## Real-time updates

Add a webhook in the settings of the repository or of the organization on GitHub:

- Payload URL: the address shown in the connection
- Content type: `application/json`
- Secret: the webhook secret saved in the connection
- Events: Issues, Issue comments, Pull requests

Every request is verified against its `X-Hub-Signature-256` signature and refused otherwise. A delivery already received (same `X-GitHub-Delivery`) is ignored.

## Deletions

The GitHub API does not list what was deleted, so deletions arrive through the webhook: a deleted or transferred issue and a deleted comment are removed at once. Without a webhook they are removed by the next full sync.

## Actions

- `create_issue`: repository, title, body, labels.
- `add_comment`: repository, number of the issue or pull request, body.

Both only write to the repositories of the connection.

## Tests

From the repository root:

```bash
uv run --package syna-connector-github pytest connectors/github
```
