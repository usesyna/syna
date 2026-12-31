---
title: Configuration reference
nav: Configuration
description: Every environment variable of the two example files, with its default and what it does. This page is generated from the files themselves.
---

Syna reads its settings from environment variables. An installation keeps them in `.env`, next to `docker-compose.yml`: see [Installation](../operate/install.md). Run `docker compose up -d --wait` after changing it: the containers read it when they start, and a plain restart does not.

The annotated examples behind this page are in the repository:

- `.env.production.example`, which becomes the `example.env` of every release. In a clone, copy it to `.env.production` and apply changes with `make up`. The stack passes the whole file to the API, the worker and the migrations, so any variable below can go in it.
- `.env.example`, for local development. Copy it to `.env`; every variable has a development default.

`SYNA_GOOGLE_CLIENT_ID` and `SYNA_GOOGLE_CLIENT_SECRET` are the OAuth client of your instance in the Google Cloud console, used when people connect their Google account for Google Meet calls and Google Calendar. Create a web application client with the redirect URI `<SYNA_PUBLIC_BASE_URL>/api/v1/google/callback`, and enable the Google Meet REST API in its project, plus the Google Calendar API if you use Google Calendar. The steps are in [Google Calendar](../connectors/google-calendar.md). When either value is empty, connecting a Google account and Google Meet calls are off.

Three variables are set by the production stack itself and are ignored in the file: `SYNA_DATABASE_URL` (the stack builds it from `POSTGRES_PASSWORD`), `SYNA_STORAGE_DIR` (the stack mounts the `storage` volume at `/var/lib/syna/storage`) and `SYNA_ATLASSIAN_IMPORT_DIR` (the stack mounts there the folder of `SYNA_ATLASSIAN_BACKUPS`, or the `atlassian-backups` volume). What goes in that folder is in [Large backups](../admin/atlassian-data-center.md#large-backups).

Model provider keys and endpoints set here are the defaults of the instance. A workspace can choose its own provider and models in **Settings, AI and usage**, under **Advanced**.

<!-- generated: configuration -->
