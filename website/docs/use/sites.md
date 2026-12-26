---
title: Public sites
nav: Sites
description: Publish a project, or a page and its sub-pages, as a read-only public website under your instance address, and keep control of what it shows.
---

A public site publishes a whole project, or one page with its sub-pages, as a read-only website. Anyone with the address can read it, with no account. The site lives on your instance at `<your Syna address>/s/<site address>`, for example `https://syna.example.com/s/docs`.

A site is not the same as a [public link](../admin/public-links.md). A public link shares one page, and optionally its sub-pages, at an address that holds a secret token. A site is a navigable website of a project, with a menu, search, databases and whiteboards, at an address you choose. Both go through a preview and an explicit confirmation, and both follow the same switches.

## Who can publish

Publishing a site uses the same two switches as public links:

1. The instance. The operator turns public publishing on or off for the whole instance with `SYNA_PUBLIC_LINKS_ENABLED`. When it is off, no site is served. See [configuration](../reference/configuration.md).
2. The workspace. **Publish on the web**, in **Settings, What each person can do**, decides whether nobody, who manages the workspace, who can write or only some groups may publish. See [Who can do what](../admin/who-can-do-what.md#what-each-person-can-do).

On top of that, a project must be visible to the whole workspace. A private project cannot be published. You can publish a site only if your role in the project is at least the role the workspace setting asks for, and your clearance covers the level you publish.

## Publish a site

A project with the right to publish has a **Site** tab. A project has one site. A page also has **Publish as a site** in its toolbar, which opens the same settings with that page as the starting page. Confirming a new starting page changes what the project's site serves, so pages outside it are no longer published.

1. Choose what to publish: the whole project, or a page and its sub-pages.
2. Choose the **highest published level**. Pages above it stay out of the site.
3. Choose the address, title, icon and theme (light or dark). The address uses lowercase letters, digits and single hyphens, up to 63 characters. It is unique on the instance.
4. Review the list of pages, databases and whiteboards. Exclude any you do not want. Excluding a page also excludes everything under it. A site holds at most 500 excluded entries and 10,000 pages and rows.
5. **Preview audience** shows what anyone on the internet would be able to read, including how many files can be downloaded. Confirm that you understand the content will be public, then **Publish site**.

Syna publishes the pages, files and database views you confirmed. If that selection changed between the preview and the confirmation, it asks you to review again. A page that is part of the site is read live when a visitor opens it, so edits to the text of a regular page show at once, without a new confirmation. An HTML page keeps showing its confirmed source until you confirm again.

## What a site shows

A site shows pages, databases, whiteboards and HTML pages. These never appear on it:

- private pages, pages with a restricted audience, and pages in the trash,
- pages that hold an inserted Ask Syna answer, and pages generated from sources or from other pages,
- comments,
- anything above the highest published level,
- anything outside the site. A reference to it shows a placeholder.

Tabs, formulas, tables of contents and dates show on the site, dates without their reminders. A button shows only when it opens a web link. Videos and audio that you confirmed play in the page. Embedded links and link preview cards show as a placeholder, and the path of the page block is left out.

Databases show only the properties and views you reviewed, as a table, board or list. A row opens as its own page. A relation to something the site does not serve shows a placeholder. Whiteboards are read-only and can be panned and zoomed. Files are downloadable only if they were part of what you confirmed.

Visitors find their way with a menu of the pages, breadcrumbs and a search box that searches the site only. The site is not indexed by search engines and is never cached. Visits are counted without cookies, and the count shows in the **Site** tab.

## Keeping control

A site serves what was confirmed. A page added to the project later, moved, or raised to another level stays out until someone who may publish reviews the audience again and confirms (**Confirm changes**). Edits to the text of a page that is already part of the site appear at once. Edits to an HTML page need a new confirmation. See [HTML pages](html-pages.md).

A site also stops being served when:

- the instance or the workspace turns publishing off,
- the project becomes private,
- the person who confirmed it can no longer publish, for example because their role or clearance changed.

**Unpublish site** takes it down at once and keeps its settings, so you can publish it again. Publishing and unpublishing are recorded in the audit log, as `site.publish` and its counterpart. See [the audit log](../admin/audit.md).

## What visitors see when something is wrong

A visitor to an address that does not exist, is unpublished or is no longer allowed gets the same "unavailable" answer. A visitor cannot tell the cases apart. Too many requests are answered with 429, as for public links.

## Not supported

- Custom domains. A site is served only under `/s/` on the address of your instance. See the [roadmap](../roadmap.md).
- Editing or commenting by visitors. A site is read-only.

## For integrations

Routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `GET /projects/{project_id}/site` | The state of the project's site. |
| `POST /projects/{project_id}/site/preview` | Preview the audience of some settings. |
| `PUT /projects/{project_id}/site` | Publish or update the site, with the preview ticket and `confirm: true`. |
| `DELETE /projects/{project_id}/site` | Unpublish it. |
