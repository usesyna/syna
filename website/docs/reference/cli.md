---
title: Command-line reference
nav: Command line
description: The syna command: recovery, backups, maintenance, the background worker, e-mail and push checks, and the demo data. It talks to the database directly and works without the web interface.
---

The `syna` command is installed with the backend. Every command talks to the database of `SYNA_DATABASE_URL`, and what it changes is recorded in the audit log with `"via": "cli"`.

How to run it:

```bash
# Production stack: inside the api container.
docker compose exec api syna <command>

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

### syna admin remove-passkeys &lt;email&gt;

Removes every passkey of a person who lost a device and ends the sessions opened with one. Their password and two-step verification stay as they are.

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

## The exam of the answers

### syna exam

```bash
syna exam [--model scripted|local|configured] [--repeat N] [--json PATH] [--compare PATH]
```

Asks about 100 questions, in Italian and in English, on an invented company, and checks the answers. Use it to know whether a new model, or a change to Syna, made the answers better or worse. It measures four things:

- **Search:** whether the right source comes first, and whether it is among the first five.
- **Ask:** whether the model was given the right sources, and whether the answer has the right facts and dates, cites the right sources, and marks the sources that disagree and no others. Some questions have sources that disagree, follow an earlier question, or are about a source with hostile instructions in it.
- **Refusals:** whether Syna says that the knowledge does not cover a question, also when the answer is in something the person may not read.
- **Leaks:** whether anything the person may not read reached the results, the model or the answer. There must be none: with a leak the command ends with an error.

The exam creates a database of its own on the same server and drops it at the end. It never reads or changes your data. The database user must be allowed to create databases.

| Option | Effect |
| --- | --- |
| `--model scripted` | The default. A script answers in place of a model: free, and the same every time. It checks search by words, access, and what the model is given. It says nothing about how a real model answers. |
| `--model local` | A model on your computer or network, at `--url` (an OpenAI-compatible address), named by `--chat-model` and, for search by meaning, `--embedding-model`. |
| `--model configured` | The model in the environment of the server. It may cost money, so the command says how many calls it makes and asks first. `--yes` skips the question. |
| `--repeat N` | How many times to ask each question: 1 with the script, 3 with a model, which does not always answer the same. |
| `--json PATH` | Also writes the whole result to a file. |
| `--compare PATH` | Shows what changed since an earlier result. With `--with PATH` it compares two files and asks nothing. |

A model chosen in the settings of a workspace is not used: `configured` means the one in the environment. The exam covers search and Ask, not the assistant that uses tools, nor agents.

## Backups

A backup is one archive with the database dump, the stored files and a manifest. The secret key is never in it. In the production stack, run these commands in a one-off container with a folder mounted for the archives: see [Back up and restore](../operate/install.md#back-up-and-restore).

### syna backup create

```bash
syna backup create [--output PATH]
```

Writes `syna-backup-<date>-<time>.tar`, readable only by its owner, into the current folder or into `--output` (a folder, or the path of the archive). It can run while Syna runs, and prints the fingerprint of the secret key the instance uses.

### syna backup verify &lt;path&gt;

Checks the manifest, every checksum and that the database dump is readable. It touches no database.

### syna backup restore &lt;path&gt;

```bash
syna backup restore PATH [--force]
```

Restores an archive into an empty database and file store, with the same `SYNA_SECRET_KEY` as the backed-up instance; it refuses another key and an archive from a newer version of Syna, and migrates an older one to the current version. `--force` replaces a database that holds data and writes over the file store: stop the API and the worker first. It refuses while anything else is connected to the database, and never replaces a database of a newer version.

## E-mail and push

### syna mail test &lt;address&gt;

Sends a test e-mail with the `SYNA_SMTP_*` settings, to check them.

### syna push keys

Prints a new key pair for push notifications, for `SYNA_VAPID_PUBLIC_KEY` and `SYNA_VAPID_PRIVATE_KEY`.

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

### syna sample top-up

```bash
syna sample top-up [--workspace ID]
```

Adds to a sample workspace what it lacks of the current sample company (conversations, databases, a nested whiteboard, pages that embed them), for a sample created by an older version. It changes and deletes nothing that is there, records each part it added so that a second run adds nothing, and prints what was added and what was already there. Without `--workspace` it works on the only sample workspace of the instance.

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
