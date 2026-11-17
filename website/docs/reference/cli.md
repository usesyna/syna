---
title: Command-line reference
nav: Command line
description: The syna command: recovery, maintenance, the background worker and the demo data. It talks to the database directly and works without the web interface.
---

The `syna` command is installed with the backend. Every command talks to the database of `SYNA_DATABASE_URL`, and what it changes is recorded in the audit log with `"via": "cli"`.

How to run it:

```bash
# Production stack: inside the api container.
docker compose -f docker-compose.prod.yml --env-file .env.production exec api syna <command>

# Development checkout: from the repository root.
uv run --directory backend syna <command>
```

The `make` targets cover the most common cases: `make setup-token` in production, `make worker` and `make demo` in development.

## Recovery

### syna admin setup-token

Prints a new token for the first-time setup page. Only the hash of a generated token is stored, so the previous one stops working. When `SYNA_SETUP_TOKEN` is set, the command says that the token is that value. Refused once the instance is set up.

### syna admin reset-password &lt;email&gt;

Sets a new password, at least 8 characters, prompted twice in a terminal or read from standard input. The person's browser sessions end.

### syna admin reset-two-step &lt;email&gt;

Turns off the two-step verification of a person who lost their device. They can set it up again after signing in.

### syna admin promote &lt;email&gt;

Makes an account an instance admin.

## Maintenance

### syna search reindex

```bash
syna search reindex [--workspace ID] [--embeddings]
```

Asks the worker to rebuild the search index of one workspace or of every workspace. `--embeddings` also computes every embedding again, which calls the embedding model for all content within each workspace's ceiling.

### syna pages backfill-memory

Mirrors into the memory the pages that are not there yet, so that they become searchable and citable.

## The worker

```bash
syna worker [--concurrency N] [--queue NAME ...]
```

Runs background jobs until stopped: syncs, indexing, embeddings, rules, imports, purges. `--concurrency` sets how many jobs run at the same time (default 4). `--queue` restricts the worker to a queue and can be repeated. Several workers can run at once. The worker refuses to start when `SYNA_SECRET_KEY` cannot decrypt the stored secrets.

## Demo data

### syna demo seed

```bash
syna demo seed [--language en|it] [--password P] [--reset-passwords] [--json PATH] [--force]
```

Creates the sample company and one demo account per persona at `demo.example`, plus a read-only agent token limited to the sample workspace and to the Internal level. On a fresh instance it also creates the instance admin `operator@demo.example` and completes the first-time setup. It prints the accounts with their passwords once.

| Option | Effect |
| --- | --- |
| `--language` | `en` (default) or `it`: the language of the sample content. |
| `--password` | One password, at least 8 characters, for every new account instead of random ones. |
| `--reset-passwords` | New passwords for existing demo accounts, and a new agent token. |
| `--json PATH` | Also writes the accounts and the token to a file only you can read. |
| `--force` | Runs on an instance configured for production. |

Running it again changes nothing unless `--reset-passwords` is given. An instance counts as configured for production when it has its own `SYNA_SECRET_KEY` or an https address; the production stack always does.

### syna demo remove

```bash
syna demo remove [--force]
```

Deactivates the demo accounts and removes the sample workspace. The last active instance admin stays active. `--force` works as above.

## Development targets

In a development checkout, `make` wraps the usual commands:

| Target | Runs |
| --- | --- |
| `make db-up` | The development database on port 5440 |
| `make migrate` | The database migrations |
| `make api` | The API with reload on `http://localhost:8010` |
| `make worker` | `syna worker` |
| `make demo` | `syna demo seed` |
| `make test`, `make lint`, `make format` | The backend tests and checks |
| `make openapi` | Regenerates `backend/openapi.json` |
| `make website`, `make website-dev` | Builds this site, or serves it on `http://localhost:4321` |
