---
title: Licence and editions
nav: Licence and editions
description: Syna is licensed under the GNU AGPL-3.0. What that means for you, and what is true about running it today.
---

## What is true today

- **Syna is self-hosted.** It runs on your own server with Docker: the database, the file store, the API, the worker and the web app. Your content and your accounts stay there.
- **It sends nothing to its makers.** Syna contacts other services only for what you and your people set up or ask for: model providers, connected sources, your mail server, push services, the pages behind links people post or capture. See [What leaves the instance](concepts/what-leaves.md).
- **It has no paid features.** There is no limit on users, pages or projects.
- **It never checks a licence key.** Everything this documentation describes works without one.
- **It is in early development.** Screens and APIs still change between versions.

## The licence

Syna is licensed under the GNU Affero General Public License, version 3 (AGPL-3.0). You can use it, change it and host it for your team for free, and there is no limit on users or features. If you offer a modified version of Syna to other people over a network, you must share your changes under the same licence. This includes people in your own organisation who use your modified instance: they must be able to get the complete source of the version they use. If you run Syna unmodified, there is nothing extra to share.

The column layout of pages uses `@blocknote/xl-multi-column`, which is licensed GPL-3.0. GPL-3.0 and AGPL-3.0 are compatible, so this dependency can stay.

There is one edition, with every feature in it. The project is funded by the people who choose to [support it](https://usesyna.com/support/), and nothing is unlocked by doing so.

## Extension points

The core has a few extension points and nothing more. An extension is a Python package registered in the `syna.extensions` entry point group; at startup it can add routes, background jobs, sign-in providers, audit destinations, access policies and steps around model calls. Access policies can only narrow what the base rule allows. The core never imports extension code. `GET /api/v1/instance` reports the edition and the capabilities of a running instance, which is how the web app knows which screens to show.

Connectors are extensions of their own kind: see [Writing a connector](develop/connectors.md).
