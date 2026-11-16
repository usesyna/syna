# Syna

Syna is a self-hosted knowledge hub for companies and individuals. It keeps a shared memory fed by connectors (GitHub, Jira, webhooks and more), a Notion-like workspace with pages, databases and whiteboards, a chat that answers with cited sources, and an MCP server that lets external agents consult and extend the memory. Access is governed by roles and confidentiality levels everywhere, including chat and MCP.

Status: early development. See the roadmap at the bottom.

## Who uses Syna

Every feature is built for a specific person doing a specific job. When a trade-off appears, the first three rows win.

| Who                 | What they come to do                                             | What they need from Syna                                                                                                                                                       |
| ------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Reader              | Find an answer or catch up on a project (often non-technical)    | Ask in plain language, get a short answer with sources they can open, and know how far to trust it (verified or auto-extracted). Never hit a dead end.                          |
| Writer              | Capture knowledge: pages, citations, databases, boards           | An editor that stays out of the way, a citation in two keystrokes, and no fear of exposing something by mistake: the confidentiality level is always visible and defaults safe. |
| Workspace admin     | Set up a company space, invite people, connect sources           | See at a glance who can access what, connect a source in a few guided steps, understand sync status and errors without reading logs.                                           |
| Solo user           | Keep a personal second brain                                     | No ceremony: a personal workspace ready right after sign-up, nothing to configure, quick capture.                                                                              |
| Agent (through MCP) | Look things up and save what it learned                          | A few well-described tools, structured results with sources and levels, predictable errors.                                                                                    |
| Operator            | Install, upgrade and back up a self-hosted instance              | One command to start, documented environment variables, clear startup errors, health checks.                                                                                   |
| Connector developer | Add a new source                                                 | A small SDK, a reference connector to copy, test helpers, no need to understand the core.                                                                                      |

### Experience principles

1. **Answers come with sources.** Every generated statement links to the memory it comes from. Auto-extracted content stays labelled until a human verifies it.
2. **Visibility is never a surprise.** The confidentiality level of what you read or write is always shown, and defaults to the safer option. When access limits what you see, the UI says results depend on your access, without revealing what is hidden.
3. **No dead ends.** Every empty state explains what the area is for and offers the next action. Every error says what happened and what to do next.
4. **First value in minutes.** A fresh install guides from the first account to the first connected source to the first answered question.
5. **Plain language, in English and Italian.** No internal jargon (chunks, embeddings, cursors) in the interface.
6. **Keyboard first, accessible always.** Command palette, visible focus, WCAG AA contrast in both themes.
7. **Fast feedback.** Edits feel instant; long operations (sync, indexing) show progress and outcome.

## Architecture

| Component     | Stack                                                           | Path                     |
| ------------- | --------------------------------------------------------------- | ------------------------ |
| API           | Python 3.12, FastAPI, SQLAlchemy 2 (async, psycopg 3), Alembic  | `backend/`               |
| Worker        | Procrastinate (Postgres-backed job queue), same codebase as API | `backend/`               |
| Web           | React, Vite, TypeScript, Tailwind CSS, TanStack Query           | `frontend/`              |
| Database      | PostgreSQL 17 with pgvector                                     | `docker-compose.yml`     |
| Connector SDK | Small, dependency-light Python package                          | `packages/connector-sdk/` |
| Connectors    | One Python package per connector (plugins)                      | `connectors/<name>/`     |
| Design        | Static reference mockups and design tokens                      | `design/`                |

Python code is a uv workspace rooted at the repository root. The frontend uses pnpm. The Python import package of the backend is `syna`.

### Tenancy

Instance → Workspace (`company` or `personal`) → Project.

- Every user gets a personal workspace when the account is created.
- Every workspace has a default project named "General".
- All content (pages, memory items, connections' imports) belongs to exactly one project.

### Roles and confidentiality levels

- Workspace roles: `owner`, `admin`, `editor`, `viewer`.
  - `owner` and `admin` manage settings, members, levels, connections and all projects.
  - `editor` creates and edits content and can add personal connections.
  - `viewer` reads, searches, chats and uses MCP in read mode.
- Projects have a visibility: `workspace` (every workspace member gets in with their workspace role) or `private` (only explicit project members, plus workspace owners and admins). A project membership may carry its own role, which replaces the workspace role inside that project.
- Each workspace owns an ordered list of confidentiality levels, identified by an integer `rank`. Defaults: Public (0), Internal (10), Restricted (20), Confidential (30). Ranks are immutable once created; names and colors can change, and new levels can be added.
- Every workspace member has a `clearance_rank`. Owners have unlimited clearance.
- Every content row stores a `level_rank`. A row is visible only if `level_rank <= clearance_rank` and the user can access its project.
- Nobody can assign a level above their own clearance, and admins cannot grant a clearance above their own.

**Single enforcement point.** `syna.permissions` computes the access scope of a user: the set of `(workspace_id, project_id, role, clearance_rank)` rows they can reach. Every query that returns content joins against this scope. REST endpoints, search, chat retrieval and MCP tools all use the same functions; access checks are never re-implemented ad hoc.

### Authentication

- Local accounts (email and password, argon2) and OIDC single sign-on.
- The first account created on a fresh instance becomes the instance admin. After that, accounts are created by invitation only.
- Browser sessions use an httpOnly cookie backed by a server-side session row.
- Personal access tokens (PAT) authenticate API and MCP clients. A token is scoped to one workspace or to all workspaces of its owner, and is either read-only or read-write. Tokens inherit the role and clearance of their owner.

### Content

- `pages`: a tree of pages inside a project. `kind` is `doc`, `database`, `whiteboard` or `row`. Docs store block content (BlockNote). Databases store a property schema; their rows are pages carrying property values; views live in `database_views`. Whiteboards store an Excalidraw scene.
- `memory_items`: the unified, searchable memory. `kind` is:
  - `source`: an item imported by a connector, a webhook or the ingest API (ticket, pull request, message, file).
  - `fact`: a short atomic statement, either extracted by an LLM or written by hand, linked to the source items it comes from.
  - `page`: the index mirror of a wiki page, so that manual pages are part of the memory.
- `memory_chunks`: text chunks of an item with their embedding.
- Pages cite memory items through an inline memory mention. Backlinks are kept in `page_memory_refs`.

Facts carry `origin` (`auto` or `manual`), `review_status` (`approved`, `pending`, `rejected`) and `verified` (confirmed by a human). Each project chooses its `fact_review_mode`: `auto` (extracted facts are saved as approved and flagged as auto-extracted) or `queue` (they wait in the review inbox until a human approves them). Only approved facts are visible to search, chat and MCP.

### Search and embeddings

- Hybrid search: PostgreSQL full-text search plus pgvector cosine similarity, fused with reciprocal rank fusion.
- A search can target one project, one workspace or every workspace the user belongs to. The access scope filter always applies.
- Embeddings come from an OpenAI-compatible API. The vector dimension is instance-wide (`SYNA_EMBEDDING_DIMENSIONS`, default 1536). A workspace may override provider and model as long as the dimension matches.
- Items are searchable by full text immediately; embeddings are computed asynchronously by the worker.

### LLM providers

Each workspace selects a provider: `anthropic` or `openai_compatible` (base URL, model, key). There are two model slots: `chat` (answers) and `fast` (automations such as summaries and extraction). Instance defaults come from environment variables. Provider secrets are stored encrypted.

### Connectors

A connector is a Python package that registers itself in the `syna.connectors` entry point group and implements the interface of `packages/connector-sdk`:

- a manifest (key, name, config schema, secret fields, capabilities),
- `pull`: incremental sync with cursor checkpointing,
- `handle_webhook`: real-time events pushed by the source,
- `actions`: optional write-back operations (create an issue, add a comment).

A connection is a configured instance of a connector. It is either shared (created by an admin for a workspace or project) or personal (owned by one user). Each connection defines the target project, the default confidentiality level of what it imports, the sync interval and its encrypted secrets. A generic webhook connector and an authenticated ingest API accept arbitrary content.

### Automations

A rule is a trigger (event type plus filter) and an action (an LLM prompt whose output is saved as a memory item or a page). Built-in behaviours ship as default rules that can be edited or disabled: summaries of long items, fact extraction, classification of incoming content (project, tags, level) and periodic digests.

### MCP

A streamable HTTP MCP server is mounted at `/mcp` and authenticated with personal access tokens. Tools cover search, reading memory items and pages, listing projects, and (with a read-write token) saving memories and creating or updating pages. External systems are never modified through MCP.

### Realtime

Pages and whiteboards are collaborative. Documents are synchronized with Yjs (pycrdt on the server).

## Repository layout

```
backend/                 FastAPI app, worker, migrations, tests
  src/syna/              import package
packages/connector-sdk/  connector interface
connectors/              connector plugins (github, jira, webhook, ...)
frontend/                web UI
design/                  reference mockups and tokens
docker-compose.yml       local and production services
```

## Development

Default local ports: PostgreSQL `5440`, API `8010`, web `5180`.

Setup instructions are added here as the components land.

## Conventions

- Everything in English: code, comments, documentation, commit messages.
- Backend: `ruff format` and `ruff check` must pass; tests run with `pytest` against a real PostgreSQL.
- Every endpoint goes through `syna.permissions`. Queries returning content always apply the access scope.
- One Alembic revision per schema change. Applied revisions are never edited.
- Frontend: API types are generated from the OpenAPI schema; every user-facing string goes through i18n (English and Italian); colors, radii and spacing come from design tokens, never hard-coded.
- Commits: one line, lowercase, at most 15 words, prefixed with `feat:`, `bugfix:`, `hotfix:`, `chore:` or `refactor:`. One logical change per commit.

## Roadmap

1. Foundation: repository, Docker Compose, tooling.
2. Vertical slice: auth, workspaces, projects and roles, pages with editor, memory with ingest API and webhooks, GitHub connector, hybrid search, MCP read tools, chat with citations.
3. Jira connector, write-back actions, fact extraction with review, memory citations in pages, OIDC, cross-workspace search.
4. Realtime collaboration, full databases (views, relations, formulas, rollups), whiteboards.
5. Automation rules with the built-in defaults.
6. Comments, notifications, version history, public share links.
7. More connectors: Confluence, Linear, Slack, Google Drive, Gmail, meeting transcripts.
