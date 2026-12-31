---
title: Installation and operations
nav: Installation
description: Install Syna on a server with Docker, create the first account, and keep the instance running: images, logs, upgrades, e-mail, push, backups and restores.
---

Syna runs with Docker Compose from two files: `docker-compose.yml`, the stack, and `.env`, its configuration. Every command on this page is run from the folder that holds them.

## Requirements

- A Linux or macOS server with Docker (Compose v2), `curl` and `openssl`.
- The images are built for amd64 and arm64.
- For HTTPS: a domain whose DNS points to the server, with ports 80 and 443 open. The certificate is obtained and renewed automatically.
- Without a domain, Syna serves plain HTTP, which is fine on a local network or for a trial.

## Install

Your assistant can do it for you, from the requirements to the first account: add the [install-syna](https://github.com/usesyna/syna/tree/main/skills/install-syna) skill with `npx skills add usesyna/syna --skill install-syna`, then ask it to install Syna. It never asks for your keys: you paste them in the file yourself.

### 1. Download the files and generate the secrets

Both files are attached to every [release](https://github.com/usesyna/syna/releases), already set to run that version.

```bash
mkdir syna && cd syna &&
curl -fsSLO https://github.com/usesyna/syna/releases/latest/download/docker-compose.yml &&
curl -fsSL https://github.com/usesyna/syna/releases/latest/download/example.env -o .env &&
chmod 600 .env &&
printf 'SYNA_SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" >> .env
```

The last line generates `SYNA_SECRET_KEY` and `POSTGRES_PASSWORD` and writes them at the end of `.env`. Run it once.

> Keep a copy of `SYNA_SECRET_KEY` apart from your backups, for example in a password manager. It encrypts the stored credentials: without it they cannot be read, even from a backup.

### 2. Set your domain

Point the DNS of a domain to the server, open ports 80 and 443, and set it in `.env`:

```env
SYNA_DOMAIN=syna.example.com
```

The HTTPS certificate is obtained and renewed automatically. Leave it empty to serve plain HTTP on `SYNA_HTTP_PORT`, for a local network or a trial. If you already run a reverse proxy, see [Behind your own proxy](#behind-your-own-proxy).

### 3. Start Syna

```bash
docker compose up -d --wait
```

The command pulls the images, applies the database migrations, starts the services and returns once they are healthy. The images are public: no login is needed.

### 4. Create the first account

```bash
docker compose exec api syna admin setup-token
```

Open the address of your instance and create the first account with the token this prints. That account becomes the instance admin.

### 5. What to do next

- [Back up](#back-up-and-restore) the instance, and copy the archives off the server.
- [Set up e-mail](#e-mail-and-push-notifications), so that invitations and notifications reach people.
- [Add a model](model-providers.md) for written answers and meaning-based search.
- [Invite people](../admin/people.md) and [connect an agent](../develop/agent-server.md).
- On a phone, open the address in the browser and add it to the home screen: Syna installs as an app.

Every other setting is optional and listed in the [configuration reference](../reference/configuration.md). After any change to `.env`, run `docker compose up -d --wait` again: a plain restart does not read it.

## Behind your own proxy

If another reverse proxy (Caddy, nginx, Traefik, a tunnel) already serves HTTPS on the server, leave `SYNA_DOMAIN` empty, publish Syna on another port and tell it the address people open:

```env
SYNA_HTTP_PORT=8080
SYNA_HTTPS_PORT=8443
SYNA_PUBLIC_BASE_URL=https://syna.example.com
```

Send everything to that port, and let WebSocket connections through: pages, whiteboards and conversations use them.

## Install from source

A clone of the repository keeps the same stack in `docker-compose.prod.yml` and its configuration in `.env.production`, wrapped by `make`. Clone `https://github.com/usesyna/syna`, copy `.env.production.example` to `.env.production`, set `SYNA_SECRET_KEY` (`openssl rand -hex 32`) and `POSTGRES_PASSWORD` (`openssl rand -hex 24`) and run `make up BUILD=1`. The first build takes several minutes. `make setup-token`, `make logs`, `make down` and `make upgrade BUILD=1` do the rest. Leave out `BUILD=1` to pull the published images.

## Images

The stack runs two images of its own, `syna-backend` (the API, the worker and the migrations) and `syna-web` (the web app behind Caddy), next to `pgvector/pgvector:pg17` for the database. There are two ways to get them:

- **Pull the published images** (the default): `ghcr.io/usesyna/syna-backend` and `ghcr.io/usesyna/syna-web`, public and for amd64 and arm64. `SYNA_VERSION` is the tag to run, see below. A fork that publishes its own images sets `SYNA_IMAGE_PREFIX` to its registry and account, with the trailing slash.
- **Build them from a clone**: add `BUILD=1` to `make up` and `make upgrade`. The images are tagged `syna-backend:local` and `syna-web:local` (the file `docker-compose.build.yml` is added to the stack).

| `SYNA_VERSION` | What runs |
| --- | --- |
| `0.1.0` or `v0.1.0` | That release, and it never changes. The right choice for a server you care about. |
| `0.1` | The newest patch of 0.1: fixes arrive with the next `docker compose pull`. |
| `latest` | The newest release, whatever it changes. |
| `edge` | The main branch, after its tests passed. For trying what comes next. |
| `sha-1a2b3c4` | One commit of the main branch, to test a fix or to find where a problem started. |

## The services

| Service | What it does |
| --- | --- |
| `db` | PostgreSQL 17 with pgvector. Data in the volume `db-data`. |
| `migrate` | Applies the database migrations, then exits. The other services wait for it. |
| `api` | The HTTP API, the realtime connections (pages, whiteboards, conversations) and the agent server. |
| `worker` | Background jobs: syncs, indexing, embeddings, rules, imports, exports, notifications. |
| `web` | The only published service. Serves the web app, proxies `/api` and `/mcp` to the API, and handles HTTPS. |

Files and attachments live in the volume `storage`, shared by the API and the worker. The containers run as user id 10001. To keep them elsewhere, see [Files on another disk or on S3](#files-on-another-disk-or-on-s3).

Two volumes are only for [imports of Confluence and Jira Data Center](../admin/atlassian-data-center.md#large-backups), and are also shared by the API and the worker: `atlassian-backups`, with the backups too large to upload, and `atlassian-work`, with the index of a backup while it is imported.

> The API runs as a single process: open collaborative documents live in its memory. Do not scale the `api` service or give it several workers. The `worker` service can run several copies.

The address users open is `SYNA_PUBLIC_BASE_URL`. When it is empty, the stack uses `https://<SYNA_DOMAIN>`, or `http://localhost` (with the port when `SYNA_HTTP_PORT` is not 80). Set it explicitly when Syna sits behind another proxy or on a different address.

## Files on another disk or on S3

Syna reads and writes files as ordinary files in one folder, `/var/lib/syna/storage` in the containers. It has no S3 support of its own. To keep the files on another disk, a network share or an S3 bucket, mount it on the server and give that folder to Syna in place of the volume, in a `docker-compose.override.yml` next to `docker-compose.yml`:

```yaml
services:
  api:
    volumes:
      - /srv/syna-files:/var/lib/syna/storage
  worker:
    volumes:
      - /srv/syna-files:/var/lib/syna/storage
```

Both services need the same folder, writable by user id 10001. An S3 bucket is mounted by a separate program, such as rclone. Choose one that can create folders, rename a file and read from the middle of it: Syna writes each file under a temporary name and then renames it.

On an instance that already has files, stop `api` and `worker`, copy the content of the `storage` volume into the folder, then run `docker compose up -d --wait`.

What changes with a bucket:

- **Speed**: every upload, download and file being read for the memory goes through the network. Opening large files and playing videos start later, and a backup takes longer because it reads every file. The database stays in its own volume: keep it on a local disk.
- **The mount is yours to look after**: Syna does not know that the folder is a bucket. If the mount is missing when the containers start, Syna sees an empty folder: existing files are reported as missing and new ones land on the server's disk. Start the mount before Docker, and watch it. The credentials of the bucket belong to the mount and not to `.env`. The free space shown in the instance settings is whatever the mount reports.
- **Backups**: `syna backup create` still puts the database and every file in one archive, read through the mount. Copies or versions kept by the bucket do not replace it: they hold the files without the database that says what each one is and who can read it.

## First account and people

Only the hash of a setup token is stored, so every run of `syna admin setup-token` prints a new one and the previous one stops working. If `SYNA_SETUP_TOKEN` is set, that value is the token instead. Until setup is done, the API also writes a token to its log at startup.

After the first account, people join by invitation from a workspace admin, or through single sign-on for allowed email domains. Every account gets a personal workspace when it is created. See [People](../admin/people.md) and [Single sign-on](single-sign-on.md).

## E-mail and push notifications

All are optional and off until configured.

- **E-mail** carries invitations and notification e-mails. Set `SYNA_SMTP_HOST` and, as your server needs, `SYNA_SMTP_PORT`, `SYNA_SMTP_USER`, `SYNA_SMTP_PASSWORD`, `SYNA_SMTP_TLS` (`starttls`, `tls` or `none`) and `SYNA_SMTP_SENDER`. Check them with `syna mail test <address>`. Without e-mail, invitation links are copied and sent by hand, and notifications stay in the app.
- **Capture by e-mail** gives every person a private address, `capture+<token>@<domain>`, whose mail lands in their captures, and lets workspace admins add an E-mail capture address connection whose mail goes through its routing rules. Set `SYNA_CAPTURE_MAIL_DOMAIN` and route that domain's mail to Syna in one of three ways: a provider or relay that posts raw MIME to `/api/v1/capture/mail/inbound` with `SYNA_CAPTURE_MAIL_WEBHOOK_SECRET` (as a Bearer token or basic authentication password); Resend inbound, with its webhook pointed at `/api/v1/capture/mail/resend` and `SYNA_CAPTURE_MAIL_RESEND_SIGNING_SECRET` and `SYNA_CAPTURE_MAIL_RESEND_API_KEY` set; or a catch-all mailbox the worker reads over IMAP every minute (`SYNA_CAPTURE_MAIL_IMAP_HOST`, `_PORT`, `_SECURITY`, `_USERNAME`, `_PASSWORD`, `_FOLDER`; a server on the LAN must be listed in `SYNA_CONNECTOR_ALLOWED_HOSTS`). A sender is believed only when the receiving server verified it (DMARC, or SPF or DKIM for the sender's own domain; with Resend, DMARC alone), read from its `Authentication-Results` header: set `SYNA_CAPTURE_MAIL_AUTHSERV_ID` to that server's name so a header the sender wrote is never read, and make a relay posting to the webhook add its own results or remove the sender's. Mail with no results at all is refused while `SYNA_CAPTURE_MAIL_REQUIRE_AUTHENTICATION` is `true`, the default.
- **Push** reaches people's browsers. Turn on **Notifications on devices** in **Settings, Accounts and sign-in**: Syna makes the keys and stores them encrypted. To keep the keys in the configuration instead, print a pair with `syna push keys` and put it in `SYNA_VAPID_PUBLIC_KEY` and `SYNA_VAPID_PRIVATE_KEY`. `SYNA_VAPID_SUBJECT` sets the contact given to push services, a `mailto:` or `https:` address; without it, it is the address of the server. The Syna app is reached through a relay that cannot read the notifications. It is not available yet, so `app_push_enabled` is off (see [the instance admin](instance-admin.md)): see [What leaves the instance](../concepts/what-leaves.md#notifications-on-phones). Leave `SYNA_PUSH_RELAY_URL` empty to send nothing to it; browsers keep working.

Run commands of the backend in the `api` container:

```bash
docker compose exec api syna mail test you@example.com
```

## Day to day

```bash
docker compose logs -f --tail 100   # follow the logs of every service
docker compose down                 # stop everything; the data is kept
docker compose up -d --wait         # start again, or apply a changed .env
```

Every service has a health check. The API answers `GET /api/v1/health` when it can reach the database; the worker is healthy while it has sent a heartbeat in the last minute. The instance admin's **Settings, Status and usage** shows the worker, the job queues, failed jobs, the embedding backlog, the migration state and storage. See [Instance administration](instance-admin.md).

## Upgrade

Syna follows semantic versioning from 0.1.0. Before 1.0, a minor release (0.2.0, 0.3.0) may contain breaking changes. The changelog, on the [release page](https://github.com/usesyna/syna/releases) of each version, calls them out: read it before you upgrade. A patch release (0.1.1) only fixes problems.

Starting the stack applies the database migrations of the new version, and they only move forward. To go back to an earlier release, set `SYNA_VERSION` back to that release and restore the backup you took before the upgrade into an empty database and file store: stop the stack and remove its volumes first (`docker compose down --volumes`, which deletes the data), then follow [Restore](#restore). A restore refuses a database of a newer version.

1. [Back up](#back-up-and-restore) the instance and read the changelog of the new release.
2. Download the Compose file of the new release. The example configuration goes to a separate file, so your `.env` is not overwritten:

   ```bash
   curl -fsSLO https://github.com/usesyna/syna/releases/latest/download/docker-compose.yml
   curl -fsSLO https://github.com/usesyna/syna/releases/latest/download/example.env
   ```

   Compare `example.env` with your `.env` and add any new setting to yours; keep your own values.
3. Set `SYNA_VERSION` in `.env` to the version written in `example.env`.
4. Pull the images and start the stack:

```bash
docker compose pull
docker compose up -d --wait
```

The `migrate` service applies the new database migrations before the API and the worker start.

## Back up and restore

A backup is one archive with the database, every stored file and a manifest (versions, counts, checksums and a fingerprint of the secret key). It never contains `SYNA_SECRET_KEY`. Keep the key separately, for example in a password manager: a restore needs it, and without it the encrypted settings cannot be read (model provider keys, connection secrets, single sign-on client secrets, members' two-step verification, public links, the secrets of bots' outgoing events and of incoming webhooks, push subscription keys).

The commands run in a one-off container of the backend image, which has the PostgreSQL client tools. The containers run as user id 10001, so the host folder that receives the archives must be writable by it.

### Create and verify a backup

A backup can be taken while Syna runs.

```bash
mkdir -p backups && sudo chown 10001:10001 backups   # once
docker compose run --rm --no-deps -v "$PWD/backups:/backups" api syna backup create --output /backups
docker compose run --rm --no-deps -v "$PWD/backups:/backups:ro" api syna backup verify /backups/<archive>.tar
```

`create` writes `syna-backup-<date>-<time>.tar`, readable only by its owner, and prints the fingerprint of the key it was made with. `verify` checks the manifest, every checksum and that the database dump is readable, without touching any database. Copy the archives off the server.

### Restore

A restore goes into an empty database and file store, with the `.env` of the backed-up instance. The restore refuses another secret key, and an archive made by a newer version of Syna. Start only the database, restore, then start everything:

```bash
docker compose pull
docker compose up -d --wait db
docker compose run --rm --no-deps -v "$PWD/backups:/backups:ro" api syna backup restore /backups/<archive>.tar
docker compose up -d --wait
```

An archive from an older version is migrated to the current version after the restore. To replace an instance that already holds data, stop it first (`docker compose stop api worker`) and add `--force`: the command says what it replaces, refuses while anything else is connected to the database, and never replaces a database of a newer version. It ends with what to check.

If the secret key does not match the database, the API and the worker refuse to start and say that `SYNA_SECRET_KEY` cannot decrypt the secrets stored in this database. Start them with the key the database was set up with.

### Practise a restore

Try a restore before you need one: on a spare machine, restore the latest archive with a copy of `.env`, sign in, open a few pages and attachments and run a sync of one connection, then remove the trial stack with `docker compose down -v`.

## Recovery from the command line

The `syna` command line works without the web interface, from inside the `api` container:

```bash
docker compose exec api syna admin reset-password maya@example.com
```

It resets passwords, turns off a locked-out person's two-step verification, promotes an instance admin and prints a new setup token. See the [command-line reference](../reference/cli.md).
