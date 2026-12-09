---
title: HTML pages
description: Keep a single self-contained HTML document in the page tree, such as a report or a small interactive tool, and show it full width or inside another page.
---

An HTML page holds one HTML document, written as source code. It sits in the page tree like any page, with a confidentiality level, a place in the trash and a history. Use it for things the page editor cannot express: a designed report, a one-off tool, a chart built with a script. Agents often create them, because an agent can write a complete HTML document in one call.

Create one with **New HTML page**. The page opens with a preview and an **HTML source** editor: **Edit source** switches between the two, and **Full-width preview** gives the document the whole width of the page. To show an HTML page inside a regular page, use the `/` menu: **New HTML page** creates one under the page and embeds it, and **Existing HTML page…** embeds one you can open. An embedded document has a height you can resize.

## What to know

- The source is one document, up to 1 MB by default (`SYNA_HTML_PAGE_MAX_BYTES` on the instance). A larger one is refused.
- The document runs in a sandbox. It is shown in an isolated frame that cannot reach your Syna session, cookies or data. Scripts, forms, downloads and links that open new windows are allowed inside the frame. It may load resources from other web addresses.
- The source is saved as you type. HTML pages are not edited by several people at once: if someone saved while you were editing, Syna tells you the page changed and asks you to copy your changes before loading the latest source.
- The page history keeps a checkpoint of the first save and then one about every ten minutes of editing in the browser, not every save. Every replacement made by an agent is its own entry.
- Viewers can open and read an HTML page. Editors of the project change it.

## Sharing

A single-page [public link](../admin/public-links.md) never includes an HTML page, and sub-pages that are HTML pages are left out. An HTML page can be part of a [public site](sites.md). Because a document can run scripts, Syna treats it with more care there. Each version of the source is confirmed when you publish the site, and the site serves the confirmed version, not the live page. An edit to an HTML page needs a new confirmation before visitors see it.

## For integrations

Agents can create, read and replace HTML pages with the tools `create_html_page`, `get_html_page` and `update_html_page`. Replacing needs the `base_revision` read with `get_html_page`, and a stale revision fails without writing. See [Agent server](../develop/agent-server.md).

Routes are under `/api/v1`: `GET` and `PUT /html-pages/{page_id}/source` read and replace the source, and `GET /projects/{project_id}/html-pages` lists the HTML pages of a project. See [API](../develop/api.md).
