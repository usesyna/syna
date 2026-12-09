---
title: Installation and operations
nav: Installation
description: Install Syna on a server with Docker, create the first account, and keep the instance running: images, logs, upgrades, e-mail, push, backups and restores.
---

The production stack is defined in `docker-compose.prod.yml` and configured by one file, `.env.production`. The commands below use Docker Compose directly. In a clone of the repository, a few `make` targets wrap the same commands.

## Requirements

- A Linux or macOS server with Docker (Compose v2) and `curl`. `git` and `make` are needed only to build from source.
- For HTTPS: a domain whose DNS points to the server, with ports 80 and 443 open. The certificate is obtained and renewed automatically.
- Without a domain, Syna serves plain HTTP, which is fine on a local network or for a trial.

## Install

Syna runs from two files of a release: the Compose file and an example of the configuration. Replace `0.1.0` with the [release](https://github.com/usesyna/syna/releases) you want.

```bash
VERSION=0.1.0
mkdir syna && cd syna
curl -fsSLO "https://raw.githubusercontent.com/usesyna/syna/v$VERSION/docker-compose.prod.yml"
curl -fsSL "https://raw.githubusercontent.com/usesyna/syna/v$VERSION/.env.production.example" -o .env.production
```

Edit `.env.production`:

| Setting | Value |
| --- | --- |
| `SYNA_SECRET_KEY` | The output of `openssl rand -hex 32`. It encrypts stored credentials: keep a copy apart from your backups. |
| `POSTGRES_PASSWORD` | The output of `openssl rand -hex 24`. Letters and digits only. |
| `SYNA_VERSION` | The release to run, for example `0.1.0`. |
| `SYNA_DOMAIN` | Your domain, for example `syna.example.com`, or empty for plain HTTP on `SYNA_HTTP_PORT`. |

Then start the stack:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --wait
```

The command pulls the images, applies the database migrations, starts the services and returns once they are healthy. The images are public: no login is needed. Every other setting is optional; see the [configuration reference](../reference/configuration.md). Model provider keys can be added later. Run the same command again after any change to `.env.production`.

To build from source instead, clone `https://github.com/usesyna/syna`, copy `.env.production.example` to `.env.production`, fill in the first two values and run `make up BUILD=1`. `make up` fails with a message while `SYNA_SECRET_KEY` or `POSTGRES_PASSWORD` is empty or still a placeholder.

## Images

The stack runs two images of its own, `syna-backend` (the API, the worker and the migrations) and `syna-web` (the web app behind Caddy), next to `pgvector/pgvector:pg17` for the database. There are two ways to get them:

- **Pull the published images** (the default): `ghcr.io/usesyna/syna-backend` and `ghcr.io/usesyna/syna-web`, public and for amd64 and arm64. `SYNA_VERSION` is the tag to run: a release such as `0.1.0` to pin a version, `latest` for the newest release, or `edge` for the main branch. Pin a release on a server you care about. A fork that publishes its own images sets `SYNA_IMAGE_PREFIX` to its registry and account, with the trailing slash.
- **Build them from a clone**: add `BUILD=1` to `make up` and `make upgrade`. The images are tagged `syna-backend:local` and `syna-web:local` (the file `docker-compose.build.yml` is added to the stack).

## The services

| Service | What it does |
| --- | --- |
| `db` | PostgreSQL 17 with pgvector. Data in the volume `db-data`. |
| `migrate` | Applies the database migrations, then exits. The other services wait for it. |
| `api` | The HTTP API, the realtime connections (pages, whiteboards, conversations) and the agent server. |
| `worker` | Background jobs: syncs, indexing, embeddings, rules, imports, exports, notifications. |
| `web` | The only published service. Serves the web app, proxies `/api` and `/mcp` to the API, and handles HTTPS. |

Files and attachments live in the volume `storage`, shared by the API and the worker. The containers run as user id 10001.

> The API runs as a single process: open collaborative documents live in its memory. Do not scale the `api` service or give it several workers. The `worker` service can run several copies.

The address users open is `SYNA_PUBLIC_BASE_URL`. When it is empty, the stack uses `https://<SYNA_DOMAIN>`, or `http://localhost` (with the port when `SYNA_HTTP_PORT` is not 80). Set it explicitly when Syna sits behind another proxy or on a different address.

## Create the first account

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec api syna admin setup-token
```

In a clone, `make setup-token` does the same.

Open the address of the instance and create the first account with this token. That account becomes the instance admin. Only the hash of a generated token is stored, so every run prints a new one and the previous one stops working. If `SYNA_SETUP_TOKEN` is set, that value is the token instead. Until setup is done, the API also writes a token to its log at startup.

After the first account, people join by invitation from a workspace admin, or through single sign-on for allowed email domains. Every account gets a personal workspace when it is created. See [People](../admin/people.md) and [Single sign-on](single-sign-on.md).

## E-mail and push notifications

Both are optional and off until configured.

- **E-mail** carries invitations and notification e-mails. Set `SYNA_SMTP_HOST` and, as your server needs, `SYNA_SMTP_PORT`, `SYNA_SMTP_USER`, `SYNA_SMTP_PASSWORD`, `SYNA_SMTP_TLS` (`starttls`, `tls` or `none`) and `SYNA_SMTP_SENDER`. Check them with `syna mail test <address>`. Without e-mail, invitation links are copied and sent by hand, and notifications stay in the app.
- **Capture by e-mail** gives every person a private address, `capture+<token>@<domain>`, whose mail lands in their captures, and lets workspace admins add an E-mail capture address connection whose mail goes through its routing rules. Set `SYNA_CAPTURE_MAIL_DOMAIN` and route that domain's mail to Syna in one of three ways: a provider or relay that posts raw MIME to `/api/v1/capture/mail/inbound` with `SYNA_CAPTURE_MAIL_WEBHOOK_SECRET` (as a Bearer token or basic authentication password); Resend inbound, with its webhook pointed at `/api/v1/capture/mail/resend` and `SYNA_CAPTURE_MAIL_RESEND_SIGNING_SECRET` and `SYNA_CAPTURE_MAIL_RESEND_API_KEY` set; or a catch-all mailbox the worker reads over IMAP every minute (`SYNA_CAPTURE_MAIL_IMAP_HOST`, `_PORT`, `_SECURITY`, `_USERNAME`, `_PASSWORD`, `_FOLDER`; a server on the LAN must be listed in `SYNA_CONNECTOR_ALLOWED_HOSTS`). A sender is believed only when the receiving server verified it (DMARC, or SPF or DKIM for the sender's own domain; with Resend, DMARC alone), read from its `Authentication-Results` header: set `SYNA_CAPTURE_MAIL_AUTHSERV_ID` to that server's name so a header the sender wrote is never read, and make a relay posting to the webhook add its own results or remove the sender's. Mail with no results at all is refused while `SYNA_CAPTURE_MAIL_REQUIRE_AUTHENTICATION` is `true`, the default.
- **Push** reaches the installed web app on people's devices. Print a key pair with `syna push keys`, put it in `SYNA_VAPID_PUBLIC_KEY` and `SYNA_VAPID_PRIVATE_KEY`, and set `SYNA_VAPID_SUBJECT` to a `mailto:` or `https:` contact.

Run commands of the backend in the `api` container:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec api syna mail test you@example.com
```

## Day to day

```bash
prod() { docker compose -f docker-compose.prod.yml --env-file .env.production "$@"; }
prod logs -f --tail 100   # follow the logs of every service
prod down                 # stop everything; the data is kept
prod up -d --wait         # start again, or apply a changed .env.production
```

In a clone, `make logs`, `make down` and `make up` do the same (add `BUILD=1` if you build).

Every service has a health check. The API answers `GET /api/v1/health` when it can reach the database; the worker is healthy while it has sent a heartbeat in the last minute. The instance admin's status page shows the worker, the job queues, failed jobs, the embedding backlog, the migration state and storage. See [Instance administration](instance-admin.md).

## Upgrade

Syna follows semantic versioning from 0.1.0. Before 1.0, a minor release (0.2.0, 0.3.0) may contain breaking changes. The changelog, on the [release page](https://github.com/usesyna/syna/releases) of each version, calls them out: read it before you upgrade. A patch release (0.1.1) only fixes problems.

Starting the stack applies the database migrations of the new version, and they only move forward. To go back to an earlier release, set `SYNA_VERSION` back to that release and restore the backup you took before the upgrade into an empty database and file store: stop the stack and remove its volumes first (`prod down --volumes`, which deletes the data), then follow [Restore](#restore). A restore refuses a database of a newer version.

1. Back up the instance and read the changelog of the new release.
2. Download the Compose file and the example configuration of the new release. The example goes to a separate file, so your `.env.production` is not overwritten:

   ```bash
   VERSION=0.2.0
   curl -fsSLO "https://raw.githubusercontent.com/usesyna/syna/v$VERSION/docker-compose.prod.yml"
   curl -fsSLO "https://raw.githubusercontent.com/usesyna/syna/v$VERSION/.env.production.example"
   ```

   Compare the example with your `.env.production` and add any new setting to yours; keep your own values.
3. Set `SYNA_VERSION` in `.env.production` to the new release. With `latest`, skip this step.
4. Pull the images and start the stack:

```bash
prod() { docker compose -f docker-compose.prod.yml --env-file .env.production "$@"; }
prod pull
prod up -d --wait
```

The `migrate` service applies the new database migrations before the API and the worker start.

In a clone, `make upgrade` pulls the latest code with `git pull --ff-only`, then the images, and restarts the services. `make upgrade BUILD=1` rebuilds the images from the code instead.

## Back up and restore

A backup is one archive with the database, every stored file and a manifest (versions, counts, checksums and a fingerprint of the secret key). It never contains `SYNA_SECRET_KEY`. Keep the key separately, for example in a password manager: a restore needs it, and without it the encrypted settings cannot be read (model provider keys, connection secrets, single sign-on client secrets, members' two-step verification, public links, the secrets of bots' outgoing events and of incoming webhooks, push subscription keys).

The commands run in a one-off container of the backend image, which has the PostgreSQL client tools. The containers run as user id 10001, so the host folder that receives the archives must be writable by it. The examples use the published images; if you build your own, define `prod` with the build file too, `docker compose -f docker-compose.prod.yml -f docker-compose.build.yml --env-file .env.production "$@"`, skip `prod pull` and use `make up BUILD=1`.

### Create and verify a backup

A backup can be taken while Syna runs.

```bash
mkdir -p backups && sudo chown 10001:10001 backups   # once
prod() { docker compose -f docker-compose.prod.yml --env-file .env.production "$@"; }
prod run --rm --no-deps -v "$PWD/backups:/backups" api syna backup create --output /backups
prod run --rm --no-deps -v "$PWD/backups:/backups:ro" api syna backup verify /backups/<archive>.tar
```

`create` writes `syna-backup-<date>-<time>.tar`, readable only by its owner, and prints the fingerprint of the key it was made with. `verify` checks the manifest, every checksum and that the database dump is readable, without touching any database. Copy the archives off the server.

### Restore

A restore goes into an empty database and file store, with the `.env.production` of the backed-up instance. The restore refuses another secret key, and an archive made by a newer version of Syna. Start only the database, restore, then start everything:

```bash
prod pull
prod up -d --wait db
prod run --rm --no-deps -v "$PWD/backups:/backups:ro" api syna backup restore /backups/<archive>.tar
prod up -d --wait
```

An archive from an older version is migrated to the current version after the restore. To replace an instance that already holds data, stop it first (`prod stop api worker`) and add `--force`: the command says what it replaces, refuses while anything else is connected to the database, and never replaces a database of a newer version. It ends with what to check.

If the secret key does not match the database, the API and the worker refuse to start and say that `SYNA_SECRET_KEY` cannot decrypt the secrets stored in this database. Start them with the key the database was set up with.

### Practise a restore

Try a restore before you need one: on a spare machine, restore the latest archive with a copy of `.env.production`, sign in, open a few pages and attachments and run a sync of one connection, then remove the trial stack with `prod down -v`.

## Recovery from the command line

The `syna` command line works without the web interface, from inside the `api` container:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec api syna admin reset-password maya@example.com
```

It resets passwords, turns off a locked-out person's two-step verification, promotes an instance admin and prints a new setup token. See the [command-line reference](../reference/cli.md).
