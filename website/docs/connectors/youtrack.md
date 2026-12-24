---
title: YouTrack connector
nav: YouTrack
description: Import issues and comments from YouTrack projects, and create issues and add comments from Syna.
---

The YouTrack connector imports issues and their comments from YouTrack projects (YouTrack Cloud or a server of your own), keeps them up to date, and can create issues and add comments from Syna. For the setup steps and rules shared by all connections, see the [overview](index.md).

## What it needs

1. Sign in to YouTrack with the account Syna should use. A dedicated account makes it clear in YouTrack what Syna changed.
2. Open the profile of the account, Account Security, and choose New token with the YouTrack scope. Copy it.
3. Save the token (`token`) and the address of your YouTrack (`site_url`) in the connection.

The token sees what its account sees. The account needs to read the projects and their issues and comments, and, only to use the matching actions, to create issues and comments. A server on a private network has to be listed in `SYNA_CONNECTOR_ALLOWED_HOSTS` (see [sources on a private network](index.md#sources-on-a-private-network)).

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| YouTrack address (`site_url`) | none | An https address such as `https://example.youtrack.cloud`, with its path if it has one, such as `https://example.com/youtrack`. |
| Projects (`projects`) | none | Short names of the projects to import, for example `ABC`. |
| Comments (`comments`) | on | Import the comments of the imported issues. |
| Import from (`start_date`) | empty | Import only issues updated on or after this date. Empty imports the whole history. |
| Restricted content (`restricted_content`) | `skip` | `skip` or `import`, for issues and comments with limited visibility. See below. |

## What is imported

| Item | Identifier | Notes |
| --- | --- | --- |
| Issue | `<issue id>` | Title `ABC-12: summary`, description as written (Markdown). Tags become labels. The reporter is the author. |
| Comment | `<issue id>#comment-<comment id>` | Child of its issue. |

The custom fields State, Type, Priority, Assignee and Due Date are kept when a project has them, and a resolved issue is marked as completed. Identifiers use the database ids of YouTrack, so moving an issue to another project changes nothing.

Not imported: articles, attachments, work items, links between issues.

## Restricted content

Issues and comments whose visibility is limited to some groups or people, and the comments of such an issue, are handled according to the setting Restricted content:

- `skip` (default): they are not imported. When an issue or a comment becomes limited, it is removed from Syna.
- `import`: they are imported and marked as restricted, so Syna stores them at the highest confidentiality level of the workspace.

## How syncs work

YouTrack is polled: there are no real-time updates. Per project, a sync reads the issues updated since the previous one, with their comments, oldest update first, and saves its position after every page, so an interruption or a rate limit resumes from there. It starts one hour before the newest update already seen, and writes search times in the time zone of the account (when the profile does not tell it, one more day is read). Reading an issue twice does no harm. A project the account can no longer read is reported without blocking the others.

## Deletions

A deleted comment that YouTrack still lists is removed by the sync that reads its issue. Deleted issues, comments removed for good and issues moved to a project outside the connection are removed by the next full sync.

## Actions

| Action | Input |
| --- | --- |
| `create_issue` | `project`, `summary`, and optionally `description` (Markdown). Projects that require other fields may refuse it. |
| `add_comment` | `issue` (an ID such as `ABC-12`), `text` (Markdown). |

Both actions write only to the projects of the connection.
