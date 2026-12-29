<div align="center">

<img src="website/public/icon.svg" width="72" alt="Syna">

# Syna

Syna is a self-hosted workspace where people and AI agents work on the same shared memory.

[![CI](https://github.com/usesyna/syna/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/usesyna/syna/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue?style=flat)](LICENSE)
[![Documentation](https://img.shields.io/badge/docs-usesyna.com-blue?style=flat)](https://usesyna.com/docs/)
[![Container images](https://img.shields.io/badge/images-GHCR-blue?style=flat)](https://github.com/orgs/usesyna/packages?repo_name=syna)
[![GitHub Discussions](https://img.shields.io/badge/discussions-GitHub-blue?style=flat)](https://github.com/usesyna/syna/discussions)

</div>

![A project roadmap in Syna, as a table with progress bars](website/public/img/f-table.webp)

Syna puts pages, databases, team chat, whiteboards, public sites and forms in one app that runs on your own server. Your team writes in it as in any workspace. Your AI agents read and write through the built-in MCP server, and anyone can ask questions with Ask Syna. Connectors keep the memory current with what happens in GitHub, Jira, Gmail and other tools. Every item has a confidentiality level, and the same check applies to people, search, Ask Syna and agents.

Syna is open source under AGPL-3.0, with no limits on users or features.

## Install

You need Docker with Compose v2, on Linux or macOS. Paste this in a terminal:

```bash
mkdir syna && cd syna &&
curl -fsSLO https://github.com/usesyna/syna/releases/latest/download/docker-compose.yml &&
curl -fsSL https://github.com/usesyna/syna/releases/latest/download/example.env -o .env &&
chmod 600 .env &&
printf 'SYNA_SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" >> .env &&
docker compose up -d --wait
```

Syna is now at `http://localhost`. Print the token that creates the first account, then open the address:

```bash
docker compose exec api syna admin setup-token
```

Your Home offers a sample company to explore, which you can remove in one click.

**Or let your assistant do it.** Add the [install-syna](skills/install-syna/SKILL.md) skill with `npx skills add usesyna/syna --skill install-syna`, then ask it to install Syna. It never asks for your keys: you paste them in the file yourself.

- [Quick start](https://usesyna.com/docs/quick-start/): the sample company, an agent and a model, in about ten minutes.
- [Installation](https://usesyna.com/docs/operate/install/): a real server, with a domain, HTTPS, backups and upgrades.

> Syna is young, and it holds what your team knows. [Back it up](https://usesyna.com/docs/operate/install/#back-up-and-restore) and keep a copy on another machine.

## Features

| | |
| --- | --- |
| **Pages** | Realtime editing, sub-pages, comments and suggested edits, history, locked pages, embeds, tabs, dates with reminders, synced blocks, two pages side by side, print |
| **Databases** | Table, board, list, calendar, gallery, timeline, feed, map, chart and form; relations, rollups, formulas, dependencies, sub-items, colors, templates, rows that repeat, dashboards, pull requests on their rows |
| **Team chat** | Channels, direct messages, threads, polls, voice messages, scheduled messages, clips, GIFs, keyword alerts, translation, guests, bots and webhooks; calls through Jitsi, your own room or Google Meet |
| **Ask Syna** | Answers with numbered sources, built only from what the person asking may read |
| **Agents in the workspace** | Members that work on their own, when mentioned or on a schedule, only where you allow it; every run is recorded and can be undone |
| **Agents of your own** | An MCP server at `/mcp` for Claude, ChatGPT, Cursor and any MCP client, with OAuth 2.1 or tokens limited to some projects and a maximum level |
| **Skills** | Versioned instructions for agents: editors draft, an admin approves, agents get only the approved version |
| **Connectors** | GitHub, Git, Jira, Linear, YouTrack, Confluence, Slack, Gmail, Google Drive, Google Calendar, IMAP, meeting transcripts and webhooks |
| **Confidentiality** | Roles per workspace and project, a level on every item, a clearance for every person; the same check for search, answers and agents |
| **Automations** | Rules that run on a change or on a schedule, and page blocks that keep themselves up to date |
| **Whiteboards** | Excalidraw boards next to pages, and inside them |
| **Sharing** | Single pages for guests, read-only public links, projects published as a site, public forms |
| **Import and export** | Notion with its databases, Obsidian, Markdown, CSV and the history of Slack; export a workspace at any time |
| **Retention** | Messages that expire after the time you choose, and a legal hold that stops every permanent deletion |
| **Other servers** | Work on another Syna server where you have an account, from your own |
| **Sign-in** | Passkeys, two-step verification, single sign-on |
| **Languages** | English and Italian |

How each part works, and what it does not do, is in the [documentation](https://usesyna.com/docs/). What comes next and today's limits are in the [roadmap](https://usesyna.com/docs/roadmap/).

## Bring your own AI

Syna works without any AI key: pages, databases, chat, connectors and full-text search are all there. With a model of yours, from Claude or OpenAI or a local one through Ollama or LM Studio, Ask Syna writes answers. Search by meaning also needs an embedding model, from OpenAI or a local one. See [Model providers](https://usesyna.com/docs/operate/model-providers/).

There is no telemetry. [What leaves the instance](https://usesyna.com/docs/concepts/what-leaves/) lists every request Syna makes and why.

## Documentation

The documentation lives at [usesyna.com/docs](https://usesyna.com/docs/). Its sources are in [`website/docs`](website/docs) in this repository.

- [Use Syna](https://usesyna.com/docs/use/pages/): pages, databases, conversations, search, Ask Syna.
- [Administer a workspace](https://usesyna.com/docs/admin/people/): people, projects and levels, guests, connections.
- [Run a server](https://usesyna.com/docs/operate/install/): installation, model providers, single sign-on, security.
- [Connectors](https://usesyna.com/docs/connectors/): what each source brings in and how to set it up.
- [Develop](https://usesyna.com/docs/develop/api/): the HTTP API, the agent server and the connector SDK.
- [Architecture and design reference](https://usesyna.com/docs/reference/architecture/): how every part is built, for contributors and operators.
- [Roadmap](https://usesyna.com/docs/roadmap/): what comes after the first release.

## Development

The backend is Python 3.12 with FastAPI and PostgreSQL 17 with pgvector; the web app is React with Vite and TypeScript. You need Docker, [uv](https://docs.astral.sh/uv/), `make`, Node.js and pnpm.

```bash
git clone https://github.com/usesyna/syna && cd syna
make dev    # database, API, worker and web app, with reload
make demo   # in another terminal, optional: demo accounts and a sample company
```

Open `http://localhost:5180`. The first run installs the dependencies, so it takes a few minutes.

Each part on its own, tests, continuous integration and code conventions are in the [architecture and design reference](website/docs/reference/architecture.md#development).

## Contributing

Questions, ideas and feature requests go to [GitHub Discussions](https://github.com/usesyna/syna/discussions), bugs to issues. Before you send a pull request, read [CONTRIBUTING.md](.github/CONTRIBUTING.md). Everyone taking part follows the [code of conduct](.github/CODE_OF_CONDUCT.md).

## Security

Do not report security problems in a public issue. Use a [private security advisory](https://github.com/usesyna/syna/security/advisories/new) or write to security@usesyna.com. The details are in [SECURITY.md](.github/SECURITY.md).

## Support the project

Syna is free, with every feature, for one person and for a company. No limits, no licence key. If it is useful to you, [help it last](https://usesyna.com/support/): sponsor it through [GitHub Sponsors](https://github.com/sponsors/gabry-ts), report what breaks, or send a fix.

There is no hosted version today. You can [join the waitlist](https://usesyna.com/cloud/) to hear if that changes.

## License

Syna is licensed under the [GNU Affero General Public License v3.0](LICENSE). The column layout of pages uses `@blocknote/xl-multi-column`, licensed GPL-3.0, which is compatible with AGPL-3.0.
