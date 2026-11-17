---
title: Installation and operations
nav: Installation
description: Install Syna on a server with Docker, create the first account, and keep the instance running: logs, upgrades, backups and restores.
---

The production stack is defined in `docker-compose.prod.yml` and configured by one file, `.env.production`. A few `make` targets wrap the Docker Compose commands.

## Requirements

- A Linux or macOS server with Docker (Compose v2), `git` and `make`.
- For HTTPS: a domain whose DNS points to the server, with ports 80 and 443 open. The certificate is obtained and renewed automatically.
- Without a domain, Syna serves plain HTTP, which is fine on a local network or for a trial.

## Install

```bash
git clone <repository-url> syna && cd syna
cp .env.production.example .env.production
```

Edit `.env.production`:

| Setting | Value |
| --- | --- |
| `SYNA_SECRET_KEY` | The output of `openssl rand -hex 32`. It encrypts stored credentials: keep a copy with your backups. |
| `POSTGRES_PASSWORD` | The output of `openssl rand -hex 24`. Letters and digits only. |
| `SYNA_DOMAIN` | Your domain, for example `syna.example.com`, or empty for plain HTTP on `SYNA_HTTP_PORT`. |

Then start the stack:

```bash
make up
```

`make up` builds the images, applies the database migrations and starts the services, and returns once they are healthy. Every other setting is optional; see the [configuration reference](../reference/configuration.md). Model provider keys can be added later. Run `make up` again after any change to `.env.production`.

## The services

| Service | What it does |
| --- | --- |
| `db` | PostgreSQL 17 with pgvector. Data in the volume `db-data`. |
| `migrate` | Applies the database migrations, then exits. The other services wait for it. |
| `api` | The HTTP API, the realtime connections of collaborative pages and the agent server. |
| `worker` | Background jobs: syncs, indexing, embeddings, rules, imports. |
| `web` | The only published service. Serves the web app, proxies `/api` and `/mcp` to the API, and handles HTTPS. |

Files and attachments live in the volume `storage`, shared by the API and the worker.

> The API runs as a single process: open collaborative documents live in its memory. Do not scale the `api` service or give it several workers. The `worker` service can run several copies.

The address users open is `SYNA_PUBLIC_BASE_URL`. When it is empty, the stack uses `https://<SYNA_DOMAIN>`, or `http://localhost` (with the port when `SYNA_HTTP_PORT` is not 80). Set it explicitly when Syna sits behind another proxy or on a different address.

## Create the first account

```bash
make setup-token
```

Open the address of the instance and create the first account with this token. That account becomes the instance admin. Only the hash of a generated token is stored, so every `make setup-token` prints a new one and the previous one stops working. If `SYNA_SETUP_TOKEN` is set, that value is the token instead. Until setup is done, the API also writes a token to its log at startup.

After the first account, people join by invitation from a workspace admin, or through single sign-on for allowed email domains. Every account gets a personal workspace when it is created. See [People and roles](../admin/people.md) and [Single sign-on](single-sign-on.md).

## Day to day

```bash
make logs   # follow the logs of every service
make down   # stop everything; the data is kept
make up     # start again, or apply a changed .env.production
```

Every service has a health check. The API answers `GET /api/v1/health` when it can reach the database; the worker is healthy while it has sent a heartbeat in the last minute. The instance admin's status page shows the worker, the job queues, failed jobs, the embedding backlog, the migration state and storage. See [Instance administration](instance-admin.md).

## Upgrade

```bash
make upgrade
```

This pulls the latest code with `git pull --ff-only`, rebuilds the images, applies the migrations and restarts the services. `SYNA_VERSION` sets the tag of the images the stack builds and runs (`latest` by default).

## Back up and restore

A backup is three things. Without all three, a restore is incomplete.

1. **The database.**
2. **The file store**: the Docker volume `syna-prod_storage`.
3. **`SYNA_SECRET_KEY`.** It decrypts the stored provider keys, connection secrets and identity provider secrets. Without it, they cannot be read.

Back up the database and the files while the stack runs:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db \
  pg_dump -U syna syna > syna.sql
docker run --rm -v syna-prod_storage:/data:ro -v "$PWD":/backup alpine \
  tar czf /backup/syna-storage.tgz -C /data .
```

Keep a copy of `.env.production` with them, in a safe place: it holds the secret key and the database password.

To restore on a new server, install the code and put back the same `.env.production`, then load the database before the migrations and the API start:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --wait db
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db \
  psql -U syna -d syna < syna.sql
docker run --rm -v syna-prod_storage:/data -v "$PWD":/backup alpine \
  tar xzf /backup/syna-storage.tgz -C /data
make up
```

If the secret key does not match the database, the API refuses to start and says that `SYNA_SECRET_KEY` cannot decrypt the secrets stored in this database. Start it with the key the database was set up with.

## Recovery from the command line

The `syna` command line works without the web interface, from inside the `api` container:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec api syna admin reset-password maya@example.com
```

It resets passwords, turns off a locked-out person's two-step verification, promotes an instance admin and prints a new setup token. See the [command-line reference](../reference/cli.md).
