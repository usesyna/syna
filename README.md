<div align="center">

<img src="website/public/icon.svg" width="72" alt="Syna">

# Syna

Syna is a self-hosted workspace where people and AI agents work on the same shared memory.

[![CI status](https://img.shields.io/github/actions/workflow/status/usesyna/syna/ci.yml?branch=main&label=CI&style=flat)](https://github.com/usesyna/syna/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/usesyna/syna?style=flat)](https://github.com/usesyna/syna/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue?style=flat)](LICENSE)
[![Documentation](https://img.shields.io/badge/docs-usesyna.com-blue?style=flat)](https://usesyna.com/docs/)
[![Container images](https://img.shields.io/badge/images-GHCR-blue?style=flat)](https://github.com/orgs/usesyna/packages?repo_name=syna)
[![GitHub Discussions](https://img.shields.io/badge/discussions-GitHub-blue?style=flat)](https://github.com/usesyna/syna/discussions)

</div>

![Syna](website/assets/screens/page-citation.png)

Syna puts pages, databases, team chat, whiteboards, public sites and forms in one app that runs on your own server. Your team writes in it as in any workspace. Your AI agents read and write through the built-in MCP server, and anyone can ask questions with Ask Syna. Connectors keep the memory current with what happens in GitHub, Jira, Gmail and other tools. Every item has a confidentiality level, and the same check applies to people, search, Ask Syna and agents.

Syna is open source under AGPL-3.0, with no limits on users or features.

It is built for:

- **Individuals** who keep notes, links, mail and code context in many places, and want their assistants to read and add to one archive they host.
- **Companies that are careful with their data**, which want AI on internal knowledge without giving every document to every person or every agent.
- **Small product and engineering teams**, which today spread their context over a wiki, a chat tool, an issue tracker and loose documents.

## What you get

- **Pages and databases.** Pages and sub-pages in a block editor with realtime collaboration. Databases with table, board, list, calendar, gallery, timeline, chart and form views, and properties such as relations, rollups and formulas.
- **Team chat.** Channels, direct and group messages, threads, mentions, reactions, bots and incoming webhooks. Calls start from a conversation through Jitsi rooms, personal meeting links or Google Meet; Syna itself carries no audio or video.
- **Ask Syna.** Answers with numbered sources you can open, built only from what the person asking may read. It does not fall back on general knowledge.
- **An MCP server for agents.** Streamable HTTP at `/mcp`, with personal access tokens or OAuth 2.1, so Claude, ChatGPT, Cursor and any client that speaks MCP read and write the same memory as your team.
- **Connectors.** GitHub, Git, Jira, Linear, Confluence, Slack, Gmail, Google Drive, Google Calendar, IMAP, meeting transcripts and webhooks, plus a capture-by-email address. Routing rules send incoming items to the right workspace, project and level.
- **Confidentiality levels.** Roles per workspace and project, a level on every item and a clearance for every person. Search, Ask Syna and the MCP server all go through the same check, and agent tokens can be limited to some projects and a maximum level.
- **Public sites and forms.** Publish a project as a read-only site under `/s/` on your instance's address, and collect answers into a database with a public form.
- **Whiteboards, automations and living blocks.** Excalidraw whiteboards, rules that run on changes or on a schedule, and page blocks that keep themselves up to date from their sources.
- **Skills for agents.** Versioned instructions in the Agent Skills format. Editors draft, a project admin approves, and connected agents get only the approved version.
- **English and Italian.** The whole interface is available in both languages.

The full list, with how each part works, is in the [documentation](https://usesyna.com/docs/).

## Bring your own AI

Syna works without any AI key. Pages, databases, chat, connectors and full-text search all work. Without a model, Ask Syna returns the best passages instead of a written answer, and meaning-based search stays off.

It gives its best with a model you choose: Claude, OpenAI, or a local model through any server that speaks the OpenAI API, such as Ollama or LM Studio. Meaning-based search needs an embedding model from OpenAI or such a server. See [Model providers](https://usesyna.com/docs/operate/model-providers/).

The code contains no telemetry. Syna contacts other systems for your model provider, the sources of your connections, and features such as e-mail and link previews in conversations (a workspace setting, on by default). [What leaves the instance](https://usesyna.com/docs/concepts/what-leaves/) describes these requests.

## Known limits

- Public sites are served under `/s/` on the instance's own address. There are no custom domains.
- The GitHub connector is not a two-way sync. It imports issues, pull requests and more, and can create issues and comments.
- Guests take part only in conversations: the channels they were added to, and direct messages with people they meet there. They cannot open pages.
- In agent mode, Ask Syna only proposes writes. The person who asked confirms each one.
- A custom connector is a Python package installed next to Syna. Adding one means rebuilding the image; there is no install from the interface.

## Quick start

You need Docker with Compose v2 and `curl`, on Linux or macOS. The images are public on `ghcr.io/usesyna/`.

```bash
VERSION=0.1.0   # the release to run, see https://github.com/usesyna/syna/releases
mkdir syna && cd syna
curl -fsSLO "https://raw.githubusercontent.com/usesyna/syna/v$VERSION/docker-compose.prod.yml"
curl -fsSL "https://raw.githubusercontent.com/usesyna/syna/v$VERSION/.env.production.example" -o .env.production
```

In `.env.production`, set `SYNA_SECRET_KEY` (the output of `openssl rand -hex 32`), `POSTGRES_PASSWORD` (the output of `openssl rand -hex 24`) and `SYNA_VERSION` (the same release). Leave `SYNA_DOMAIN` empty for plain HTTP on `http://localhost`, or set it to a domain that points to the server to get HTTPS. Then start the stack:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --wait
```

On a trial instance, load the sample company to explore Syna with several accounts, each with a different role and clearance:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec api syna demo seed --force
```

The command prints the passwords once. On a fresh instance it also creates an instance admin, `operator@demo.example`, and completes the first-time setup, so do not run it on a server you mean to keep. The [quick start guide](https://usesyna.com/docs/quick-start/) walks through the sample, connecting an agent and adding a model. For a real server, with HTTPS, backups and upgrades, follow [Installation](https://usesyna.com/docs/operate/install/).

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
uv sync         # create .venv with the backend and its development tools
make db-up      # start PostgreSQL with pgvector on port 5440
make migrate    # apply the database migrations
make demo       # optional: demo accounts and a sample company
```

Then run each of these in a terminal of its own:

```bash
make api                                  # API with reload on http://localhost:8010
make worker                               # background jobs
cd frontend && pnpm install && pnpm dev   # web app on http://localhost:5180
```

The full setup, tests, continuous integration and code conventions are in the [architecture and design reference](website/docs/reference/architecture.md#development).

## Contributing

Questions and ideas go to [GitHub Discussions](https://github.com/usesyna/syna/discussions), bugs and concrete feature requests to issues. Before you send a pull request, read [CONTRIBUTING.md](.github/CONTRIBUTING.md). Everyone taking part follows the [code of conduct](.github/CODE_OF_CONDUCT.md).

## Security

Do not report security problems in a public issue. Use a [private security advisory](https://github.com/usesyna/syna/security/advisories/new) or write to security@usesyna.com. The details are in [SECURITY.md](.github/SECURITY.md).

## Support the project

Syna is free and stays free to self-host. If it is useful to you, you can support its development through [GitHub Sponsors](https://github.com/sponsors/gabry-ts).

A managed cloud version is being considered. A waitlist will open soon; there is no date or promise yet.

## License

Syna is licensed under the [GNU Affero General Public License v3.0](LICENSE). The column layout of pages uses `@blocknote/xl-multi-column`, licensed GPL-3.0, which is compatible with AGPL-3.0.
