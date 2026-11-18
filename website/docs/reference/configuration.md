---
title: Configuration reference
nav: Configuration
description: Every environment variable of the two example files, with its default and what it does. This page is generated from the files themselves.
---

Syna reads its settings from environment variables. The repository ships two annotated examples:

- `.env.production.example`, for the production stack (`docker-compose.prod.yml`). Copy it to `.env.production`. The stack passes the whole file to the API, the worker and the migrations, so any variable below can go in it.
- `.env.example`, for local development. Copy it to `.env`; every variable has a development default.

Run `make up` again after changing `.env.production`: the containers read it when they start.

Two variables are set by the production stack itself and are ignored in `.env.production`: `SYNA_DATABASE_URL` (the stack builds it from `POSTGRES_PASSWORD`) and `SYNA_STORAGE_DIR` (the stack mounts the `storage` volume at `/var/lib/syna/storage`).

Model provider keys and endpoints set here are the defaults of the instance. A workspace can choose its own provider and models in its settings.

<!-- generated: configuration -->
