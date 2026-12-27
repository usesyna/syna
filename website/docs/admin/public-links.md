---
title: Public links
description: Decide who may publish pages with a public link, what a link shows, and how to review and revoke the links of a workspace.
---

A public link publishes one page, read-only, to anyone who has the address. No account is needed. It is the widest audience Syna has, so it is off by default in company workspaces, it needs a preview and an explicit confirmation to create, and it never shows more than what was confirmed. This page covers the switches you control and how to keep an eye on the links that exist.

In the app, owners and admins find them in **Settings**: **Publish on the web** in [**What each person can do**](who-can-do-what.md#what-each-person-can-do), **Pages on the web** for the list of links and **Name of the workspace on the pages** in **Sharing and data**. A person publishes a page from its **Share** button, **Share on the web**, which shows the preview described below and asks for confirmation. All routes are under `/api/v1`.

## The switches

Two settings decide whether publishing is possible.

1. The instance. The operator turns public links on or off for the whole instance with `SYNA_PUBLIC_LINKS_ENABLED`. When it is off, no link is served and every existing link shows as unavailable. See [configuration](../reference/configuration.md).
2. The workspace. `public_links` in the workspace settings says who may publish:

| Value | Who may publish |
| --- | --- |
| `off` | **Nobody**. This is the default in company workspaces. |
| `admins` | **Who manages the workspace**: owners and admins. |
| `editors` | **Who can write**: editors of the page and above. This is the default in personal workspaces. |
| `groups` | **Only these groups**: owners, admins and the people of the groups in `allowed_groups`, where they can edit the page. |

Change it with `PATCH /workspaces/{workspace_id}/settings`. Allowing more people to publish, and turning on the workspace name on public pages, need a browser session. Setting it to `off` suspends every link of the workspace at once, and every form and site, unless you choose to [leave what is there](who-can-do-what.md#what-is-already-there).

A second setting, `public_links_show_workspace`, decides whether public pages show the name of your workspace. It is off by default, and the preview of every link says whether the name will be shown. Changes to settings are audited as `workspace.change_settings`.

## Who may create and manage a link

Someone may create, change and see the address of a link when all of these hold:

- the instance and the workspace allow publishing,
- their role in the page's project is at least the role the workspace setting asks for,
- their clearance covers the level of the page,
- the page is not in the trash,
- they use a signed-in browser session, not an access token.

Anyone who can edit the page can revoke its link. Owners, admins and who has the duty **Security and activity** can also list and revoke every link in the workspace, as long as they can open the page.

## What a link serves

A link serves the page it was created on, and optionally its sub-pages. A sub-page is included only when it is:

- in the same project,
- not in the trash,
- not above the level of the shared page.

A link never serves more than 500 pages. A sub-page is reached only through its parent, so a page that is not served hides everything under it. A link can have an expiry date, which must be in the future. After it, the link stops serving.

Visitors read the stored content of the pages, not a live editing session. Edits to confirmed pages show at once.

### What stays out

Syna prepares the content before it leaves:

| In the page | On the public page |
| --- | --- |
| Citations of memory | A placeholder, with no title and no id. |
| Mentions of pages outside the link | A placeholder. |
| Mentions of people | The name as plain text only when that name is already written in the page, otherwise a placeholder. Never an id. |
| Living blocks | Left out with everything they hold. |
| Embedded whiteboards and databases | Left out with their block: no id, title, preview or rows. |
| Comments | Removed, suggested edits included. |
| Tabs, formulas, tables of contents | Shown. |
| Embedded links | Shown in their frame. |
| Link preview cards | Title, description and site, without the picture. |
| Buttons | Shown only when they open an `https` link. |
| Dates | The date, without who is reminded. |
| Path of the page | Left out. |
| Attached files, videos and audio | Downloadable, or playable in the page, only if they were confirmed. A file the link does not serve keeps its block with an empty address. |
| Links and media | Only `http`, `https` and `mailto` addresses go through. |

## Publish a page

1. Preview what would become public: `POST /pages/{page_id}/public-link/preview` with `include_subpages`. The answer counts the sub-pages, files, citations, page mentions, people and living blocks, says whether the workspace name will show, and lists the `page_ids` and `attachment_ids` it would publish.
2. Create the link: `POST /pages/{page_id}/public-link` with `confirm: true`, optionally `include_subpages` and `expires_at`. Send back the `page_ids`, `attachment_ids`, `level_rank` and `project_id` of the preview you showed, so nothing else gets published if the page changed meanwhile. Without `confirm`, Syna answers 409 `public_link.confirmation_required`; without those four fields, 422 `public_link.scope_required`; and when the page changed since the preview, 409 `public_link.preview_stale` with the new preview in `params.preview`, to show and confirm again. A page that already has a live link answers 409 `public_link.exists`, and an expiry in the past 422 `public_link.expiry_in_past`.

A page has at most one live link. The answer includes the address to share, which only people who can manage the link receive: `<SYNA_PUBLIC_BASE_URL>/share/<token>`. The token is part of the address, so treat the address as a secret that anyone who has it can use.

Change a link with `PATCH /pages/{page_id}/public-link`. Anything that shows more needs `confirm: true` again: turning sub-pages on, extending the expiry or removing it, and resuming. Revoke it with `DELETE /pages/{page_id}/public-link`. A revoked link is gone for good, the page can get a new one later, and the old address never works again.

## Statuses

Each link has one status.

| Status | Meaning |
| --- | --- |
| `active` | Anyone with the address reads the page now. |
| `suspended` | Not served. The reason says why. |
| `expired` | Its expiry date has passed. |
| `unavailable` | Not served for now, for example because the instance turned public links off. |

A link is suspended, with a reason, when:

- `level_raised`: the shared page was raised above the level confirmed,
- `trashed`: the shared page went to the trash,
- `moved`: the shared page moved to another project,
- `setting_off`: whoever published it could no longer publish after a change of the workspace setting,
- `cannot_publish`: the person who confirmed the link could not create it now, because their role, clearance or membership changed, or the workspace rule became stricter.

The first four reasons are recorded when they happen, so that undoing the change does not publish again silently. `cannot_publish` is different: it is decided each time the link is read, and ends by itself as soon as the person who confirmed it may publish again. Someone who may publish resumes the link with a new preview and confirmation (`PATCH` with `resume` and `confirm`). They become the person who confirmed it.

## Pages added later stay private

A link serves what was confirmed. A sub-page created, moved or restored under the shared page later, or a file added to one of its pages, stays private until someone who may publish previews and confirms the link again. A link that has such pending sub-pages or files shows their counts to the people who manage it. A sub-page raised above the shared page, or trashed, is withdrawn from the link with everything under it until the link is confirmed again.

## Review the links of the workspace

`GET /workspaces/{workspace_id}/public-links` lists every link that is not revoked, for owners, admins and who looks after the security. Each entry shows the page, status and reason, whether sub-pages are included, the level confirmed, the expiry, who created and confirmed it, when it was last viewed and how many times. You see only links on pages you can open, in your projects and within your clearance. A page title appears only if you can open the page.

In the app, open **Pages on the web**: each page shows who published it, its visits and its expiry, with **Look at the page** and **Take it off the web**. Through the API, revoke any of them with `DELETE /workspaces/{workspace_id}/public-links/{link_id}`.

Review the list regularly. Pay attention to links with no expiry, links nobody has viewed in months, and links on pages whose level has changed.

## What visitors and logs see

Visitors do not sign in. The public address answers 404 for every failure, whatever the reason, so a visitor cannot tell whether a page exists. The one exception is too many requests, answered with 429 and `Retry-After`. Responses ask search engines not to index the page and are never cached. Each visitor address may make 120 requests a minute to public pages, counted across all the links of the instance. Syna keeps the token of a link out of its own access log.

Creating, changing, resuming, suspending and revoking a link are audited as `public_link.create`, `public_link.update`, `public_link.resume`, `public_link.suspend` and `public_link.revoke`, with the page and project but never the token or a title. See [the audit log](audit.md).
