---
title: Whiteboards
description: Draw diagrams and sketches together on an Excalidraw canvas, with the same levels and trash as pages.
---

A whiteboard is a canvas for diagrams, flows and sketches, drawn together in real time. Syna uses the Excalidraw format, so shapes, arrows, text, frames and images behave as they do in Excalidraw.

A whiteboard belongs to a project and sits at the level of the project, next to its pages rather than inside the page tree. It cannot be placed under a page.

## Who can see a whiteboard

A whiteboard has its own confidentiality level, like a page. A new whiteboard takes the project's default level unless you choose another one within your clearance. You can open it when you can read that level in its project.

- Viewers see the drawing as it changes but cannot draw.
- Editors create, draw, rename, move and delete whiteboards, and change their level.
- Admins can delete a trashed whiteboard for good.

Lowering the level of a whiteboard widens its audience, so it needs a confirmation. You can preview it first, and the change is recorded in the audit log with the number of people who gained access. See [Projects and levels](../admin/projects-and-levels.md).

You can move a whiteboard to another project of the same workspace if you are an editor in both. Its images move with it.

## Images

You can add PNG, JPEG, GIF, WebP and SVG images to a whiteboard. Each image is stored at the whiteboard's level and follows it: when the whiteboard is raised or moved, its images are too, and when it is deleted for good, its images are deleted with it.

## Find a whiteboard

The text written on a whiteboard (text elements and frame names) is copied into the memory a little after each change, at the project and level of the whiteboard. Search and Ask Syna therefore find a whiteboard by the words on it, with the same access rules as everything else. Shapes and images are not searchable.

Each whiteboard can also keep a preview image (PNG or SVG, up to 512 KB) so that lists can show a thumbnail.

## Delete and restore

Deleting a whiteboard moves it to the whiteboard trash of its project for 30 days (or what the operator set in `SYNA_TRASH_RETENTION_DAYS`). Editors can restore it from there. After that it is deleted for good, with its images.

Whiteboards have no revisions: there is no earlier version to go back to.

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `GET /projects/{project_id}/whiteboards` | Whiteboards of a project. |
| `POST /projects/{project_id}/whiteboards` | Create a whiteboard. |
| `GET /whiteboards/{whiteboard_id}/scene` | The scene as stored, including what connected people drew until now. |
| `PUT /whiteboards/{whiteboard_id}/level` | Change the level; `dry_run` previews it, `confirm_lowering` is required to lower it. |
| `POST /whiteboards/{whiteboard_id}/images` | Upload an image for the scene. |
| `GET /projects/{project_id}/whiteboard-trash` | Trashed whiteboards of a project. |
