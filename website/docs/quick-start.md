---
title: Quick start
description: Run Syna on your machine with Docker, load the sample company and see how access shapes search, answers and conversations. About ten minutes, most of it spent pulling the images.
---

This guide starts the production stack on one machine, without a domain, and fills it with the sample company: Larchwood, a fictional maker of Dispatch, a scheduling app for maintenance teams. Every account of the sample has a different role and clearance, so you can sign in as several people and compare what each one sees.

For a real installation, with a domain and HTTPS, follow [Installation](operate/install.md) instead.

## What you need

- Docker with Compose v2, on Linux or macOS. `docker compose version` tells you if you have it.
- `curl` and `openssl`, which most systems already have.
- Port 80 free on the machine, or another port of your choice.

No model provider key is needed to start. Pages and full-text search work without one; see [Add a model provider](#add-a-model-provider) at the end.

## 1. Download two files

Syna runs from a Compose file and a configuration file, both attached to every [release](https://github.com/usesyna/syna/releases). Paste this in a terminal:

```bash
mkdir syna && cd syna &&
curl -fsSLO https://github.com/usesyna/syna/releases/latest/download/docker-compose.yml &&
curl -fsSL https://github.com/usesyna/syna/releases/latest/download/example.env -o .env &&
chmod 600 .env &&
printf 'SYNA_SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" >> .env
```

The last line writes the two secrets Syna needs, freshly generated, at the end of `.env`. Run it once: the database keeps the password it starts with.

There is nothing else to edit. Syna is served over plain HTTP at `http://localhost`. If port 80 is taken, set `SYNA_HTTP_PORT=8080` in `.env` and use `http://localhost:8080` below.

## 2. Start Syna

```bash
docker compose up -d --wait
```

Compose pulls the images, prepares the database and starts four services: the database, the API, the worker and the web server. The command returns when they are healthy. The images are public: no login is needed.

If something does not start, see [Troubleshooting](operate/troubleshooting.md).

## 3. Load the sample company

This step creates several accounts, to compare what each person sees. To start with an account of your own instead, [create it](operate/install.md#4-create-the-first-account) and choose **Load the sample company** on your Home.

```bash
docker compose exec api syna demo seed --force
```

The command creates the sample workspace and one account per kind of person, all at `demo.example`, and prints a table with their passwords. The workspace has projects, levels, pages that cite their sources, two connected sources, facts, databases with board, calendar and table views, whiteboards, comment threads, rules with a living block, saved answers of Ask Syna and team conversations: four channels, a direct conversation, a bot and a scheduled message. Copy it: the passwords are shown only once. It also prints a read-only agent token, limited to the sample workspace and to the Internal level.

`--force` is needed because the stack always runs with its own secret key, which `syna demo seed` treats as a production instance: demo accounts have passwords printed in a terminal, so the command makes you say you want them. Add `--language it` for the Italian version of the company, Larice Software. Running the command again changes nothing; `--reset-passwords` sets new passwords and replaces the agent token.

On a fresh instance the command also creates `operator@demo.example`, an instance admin with no access to the company's content, and completes the first-time setup, so you do not need a setup token.

## 4. Sign in as different people

Open `http://localhost` and sign in with one of the accounts. You land in your personal workspace: open the workspace switcher at the top left of the sidebar and choose **Larchwood**.

| Account | Who | What to try |
| --- | --- | --- |
| `admin@demo.example` | Maya Lindqvist, owner of the sample company | Everything, Confidential pay data included: people, sources, the review queue, **Who sees what** in **Settings, People and access**, removing the sample. |
| `writer@demo.example` | Daniel Okafor, editor, clearance Restricted | Write pages with citations; open the Restricted contract summary and incident review; read the private conversation with the support lead. |
| `reader@demo.example` | Priya Raman, viewer, clearance Internal | Search and read; Restricted and Confidential items stay out of reach, the private People project is not even listed. |
| `support@demo.example` | Tomás Ferreira, viewer, editor in Customer support only | Edit the support handbook while everything else is read-only; review the facts waiting in the support queue. |
| `solo@demo.example` | Sam Whitaker, personal workspace only | A personal second brain: notes and pages nobody else sees. |
| `operator@demo.example` | Instance operator, no workspace access | The server's accounts, settings and status; it cannot read the company's content. |

Things worth comparing between Daniel and Priya:

- Search for `harbourline renewal`. Daniel sees the Restricted renewal email and the contract summary; Priya does not, and nothing tells her that more exists.
- Open the page "Dispatch 3.0 launch plan" (sidebar, **Projects**, **Dispatch 3.0 launch**). Both see the citation of the call note about the rollout order. The link to the pricing page, which is Restricted, reads "Not available to you" for Priya, with no title.
- The project "People and operations" is private: neither of them sees it. Maya does.
- Under **Conversations**, the channel #compensation is Confidential: only Maya sees that it exists.

Search opens from the field at the top of the sidebar (⌘K or Ctrl+K). The [HTTP API](develop/api.md) and the interactive documentation at `http://localhost/api/v1/docs` reach everything the screens do.

## 5. Connect an agent

The token printed in step 3 works with any client of the Model Context Protocol. Point the client at `http://localhost/mcp` with the header `Authorization: Bearer <token>`, then ask it to search the sample, for example for the go/no-go date of Dispatch 3.0. The token is read-only and reads up to the Internal level, so the agent misses the same items as Priya. It was created without the conversations option, so it reads no conversation either. See [Agent server](develop/agent-server.md).

## Add a model provider

Without a model key, Syna still stores, links and searches everything by its words. A search says that it matched words only, Ask Syna returns the best passages instead of a written answer, and rules that need a model wait.

To turn on answers, rules and meaning-based search, add a key to `.env` and start the stack again with the command of step 2:

```env
ANTHROPIC_API_KEY=...
OPENAI_API_KEY=...
```

With an Anthropic key, answers and rules use Anthropic. Meaning-based search needs an OpenAI-compatible embeddings endpoint: `OPENAI_API_KEY`, or the `SYNA_EMBEDDING_BASE_URL`, `SYNA_EMBEDDING_API_KEY` and `SYNA_EMBEDDING_MODEL` settings. The worker computes the embeddings of existing content in the background. See [Model providers](operate/model-providers.md) and [What leaves the instance](concepts/what-leaves.md).

## Remove the sample, or everything

```bash
# Deactivate the demo accounts and remove the sample workspace.
docker compose exec api syna demo remove --force

# Stop the stack. The data is kept in Docker volumes.
docker compose down
```

To delete the data as well, remove the stack's volumes with `docker compose down --volumes`. This cannot be undone.
