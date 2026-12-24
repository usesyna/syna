# Syna YouTrack connector

Imports issues and their comments from YouTrack projects (YouTrack Cloud or a server of your own, over https), keeps them up to date, and can create issues and add comments from Syna.

## Permanent token

1. Sign in to YouTrack with the account Syna should use. A dedicated account makes it clear in YouTrack what Syna changed.
2. Open the profile of the account, Account Security, and choose **New token** with the **YouTrack** scope. Copy it.
3. Save the token and the address of your YouTrack (`https://example.youtrack.cloud`, or with its path such as `https://example.com/youtrack`) in the connection.

The token sees what its account sees. The account needs to read the projects and their issues and comments, and, only to use the matching actions, to create issues and comments.

A server on a private network has to be listed in `SYNA_CONNECTOR_ALLOWED_HOSTS`.

## What is imported

| Item    | Identifier                        | Notes                                                                                                                 |
| ------- | --------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Issue   | `<issue id>`                      | Title `ABC-12: summary`, description as written (Markdown). Tags become labels. The reporter is the author.           |
| Comment | `<issue id>#comment-<comment id>` | Child of its issue.                                                                                                   |

The custom fields State, Type, Priority, Assignee and Due Date are kept when a project has them, and a resolved issue is marked as completed. Identifiers use the database ids of YouTrack, so moving an issue to another project changes nothing.

Issues and comments whose visibility is limited to some groups or people, and the comments of such an issue, are handled according to the setting "Restricted content":

- `skip` (default): they are not imported. When an issue or a comment becomes limited, it is removed from Syna.
- `import`: they are imported and marked as restricted, so that Syna stores them at the highest confidentiality level of the workspace.

## How a sync works

YouTrack is polled: there is no webhook. Per project, a sync reads the issues updated since the previous one, with their comments, oldest update first, and saves its position after every page. It starts one hour before the newest update already seen, and writes search times in the time zone of the account (when the profile does not tell it, one more day is read). Reading an issue twice does no harm. A project the account can no longer read is reported without blocking the others.

## Deletions

A deleted comment that YouTrack still lists is removed by the sync that reads its issue. Deleted issues, comments removed for good and issues moved to a project outside the connection are removed by the next full sync.

## Actions

- `create_issue`: project, summary, description (Markdown). Projects that require other fields may refuse it.
- `add_comment`: issue ID such as `ABC-12`, text (Markdown).

Both actions only write to the projects of the connection.

## Tests

From the repository root:

```bash
uv run --package syna-connector-youtrack pytest connectors/youtrack
```
