---
title: Licence and editions
nav: Licence and editions
description: What is true today about running Syna, and what will be announced with its first public release.
---

## What is true today

- **Syna is self-hosted.** It runs on your own server with Docker: the database, the file store, the API, the worker and the web app. Your content and your accounts stay there.
- **It sends nothing to its makers.** Syna contacts other services only for what you and your people set up or ask for: model providers, connected sources, your mail server, push services, the pages behind links people post or capture. See [What leaves the instance](concepts/what-leaves.md).
- **It never checks a licence key.** Everything this documentation describes works without one.
- **It is in early development.** Screens and APIs still change between versions.

## What is not announced yet

The licence of Syna, and whether there will be editions, will be announced with its first public release. This site makes no claim about either, and gives no dates.

## Extension points

The core has a few extension points and nothing more. An extension is a Python package registered in the `syna.extensions` entry point group; at startup it can add routes, background jobs, sign-in providers, audit destinations, access policies and steps around model calls. Access policies can only narrow what the base rule allows. The core never imports extension code. `GET /api/v1/instance` reports the edition and the capabilities of a running instance, which is how the web app knows which screens to show.

Connectors are extensions of their own kind: see [Writing a connector](develop/connectors.md).
