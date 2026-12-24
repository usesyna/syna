---
title: Whiteboards
description: Draw diagrams and sketches together, nest a board under a page or show it inside one, and put pages, databases and other boards on a board as cards.
---

A whiteboard is a canvas for diagrams, flows and sketches, drawn together in real time. It uses the Excalidraw editor, so shapes, arrows, text, frames, freehand lines and images behave as they do there.

## Where a whiteboard lives

A whiteboard belongs to a project and sits in its tree, in one of two places:

- at the top level of the project: **New**, then **Whiteboard**, beside the project's name, or in the palette;
- under a page, as a leaf of the tree: the "…" of the page in the sidebar, **New whiteboard inside**, or **Whiteboard** in the `/` menu of the page, which also shows the new board in the page.

A board never has pages or boards under it. To move it, use **Move to…** in its "…" menu in the sidebar and pick a page or the top level of a project; it goes last under that page, and its images come along.

A board under a page follows that page. It is never less confidential than the page: moving it under a more confidential page raises it, and the dialog says so. It goes to the trash with the page, comes back with it, moves with it to another project and is deleted for good with it. Its level badge then reads **Follows its page**.

## Show a board inside a page

In a page, type `/` and choose **Whiteboard** (a new board, nested under this page) or **Existing whiteboard…** (any board you can open). The page shows the board as it is and keeps up with changes; click it to draw there, or **Open as page** to open it full size. The board takes the width of the page and the height its drawing needs, within limits. Drag the bottom edge to set a height yourself.

The page holds only the board's id: nothing of the board is copied into the page's text, its search entry or a public link. A reader who cannot open the board sees "Restricted" in its place. A board shown in a page is not nested under it unless it was created there.

## Put pages, databases and boards on a board

Choose **Page…** at the top right of the board and pick a page, a database or another whiteboard you can open. It appears on the board as a card with its title; **Open** shows it beside the board.

A card carries only the kind and id of what it shows. Each person sees it as they may: someone who cannot open the target sees "This can't be shown", with no title. Neither the board's text, its preview image nor its search entry holds anything of a card's target. Cards add the board to the backlinks of what they show and to the [knowledge graph](graph.md).

Only Syna's own pages, databases and boards can be cards. Links to other websites cannot be embedded on a board: the server never fetches anything for a board.

## Who can see and draw

A whiteboard has its own confidentiality level, like a page. A new board at the top of a project takes the project's default level; one under a page takes the page's level. You can open it when you reach its project and your clearance is at or above its level.

- Viewers see the drawing as it changes, with **View only** at the top, but cannot draw.
- Editors create, draw, rename, move and delete whiteboards, and change their level.
- Admins can delete a trashed whiteboard for good.

**Change the level** from the level badge at the top. Lowering it widens the audience: the dialog shows how many people will be able to open the board and asks you to confirm. The change is recorded in the audit log. You can move a board to another project of the same workspace if you are an editor in both; a move that lets more people read it shows who gains access first.

## Images

You can add PNG, JPEG, GIF, WebP and SVG images. Each image is stored at the whiteboard's level and follows it: when the board is raised or moved, its images are too, and when it is deleted for good, its images go with it.

## Find and export a whiteboard

The text written on a board (text elements and frame names) reaches the memory a little after each change, at the project and level of the board. Search and Ask Syna find a board by the words on it, under the same access rules; a result opens the board. Shapes and images are not searchable.

**Download as PNG** and **Download as SVG** are in the board's "…" menu. A board keeps a preview image that lists and pages show; a board created by an agent has none until a person next edits it.

## Delete and restore

**Move to trash** keeps a board in the project's trash for 30 days (or what the operator set in `SYNA_TRASH_RETENTION_DAYS`). Editors restore it from there; **Undo** right after works too. After that it is deleted for good, with its images.

Whiteboards have no revisions: there is no earlier version to go back to.

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md). Agents draw on boards through the [agent server](../develop/agent-server.md).

| Route | What it does |
| --- | --- |
| `GET /projects/{project_id}/whiteboards` | Whiteboards of a project. |
| `POST /projects/{project_id}/whiteboards` | Create a whiteboard, optionally under a page (`parent_page_id`). |
| `GET /whiteboards/{whiteboard_id}/scene` | The scene as stored, including what connected people drew until now. |
| `GET /whiteboards/{whiteboard_id}/cards` | The targets of the board's cards, as the caller may see them. |
| `POST /whiteboards/{whiteboard_id}/move` | Move a board; `dry_run` previews it, `confirm_widening` confirms a move that widens its audience. |
| `PUT /whiteboards/{whiteboard_id}/level` | Change the level; `dry_run` previews it, `confirm_lowering` is required to lower it. |
| `POST /whiteboards/{whiteboard_id}/images` | Upload an image for the scene. |
| `GET /projects/{project_id}/whiteboard-trash` | Trashed whiteboards of a project. |
