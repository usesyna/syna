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
  - `guest` is an external person who only takes part in the conversations they were added to: no projects, pages, memory or search.
- Projects have a visibility: `workspace` (every workspace member gets in with their workspace role) or `private` (only explicit project members, plus workspace owners and admins). A project membership may carry its own role, which replaces the workspace role inside that project.
- Each workspace owns an ordered list of confidentiality levels, identified by an integer `rank`. Defaults: Public (0), Internal (10), Restricted (20), Confidential (30). Ranks are immutable once created; names and colors can change, and new levels can be added.
- Every workspace member has a `clearance_rank`. Owners have unlimited clearance.
- Every content row stores a `level_rank`. A row is visible only if `level_rank <= clearance_rank` and the user can access its project.
- Nobody can assign a level above their own clearance, and admins cannot grant a clearance above their own.

**Single enforcement point.** `syna.permissions` computes the access scope of a user: the set of `(workspace_id, project_id, role, clearance_rank)` rows they can reach. Every query that returns content joins against this scope. REST endpoints, search, chat retrieval and MCP tools all use the same functions; access checks are never re-implemented ad hoc.

### Trust rules

These rules hold for every feature, including background jobs, chat and MCP.

- **Titles are content.** Anything the user cannot access is rendered as a restricted placeholder with no title, snippet or count: in citations, page trees, backlinks, breadcrumbs, mention search, notifications and result totals. Existence is content too: a reference to something that does not exist, or that belongs to another workspace, looks exactly like one to something the user cannot access.
- **Derived content never widens the audience.** Facts, summaries, digests and saved answers live in the project of their inputs and take the highest level among them.
- **Widening is explicit.** Lowering a level, giving a project a broader visibility or retargeting a connection shows an audience preview (who gains access to how much) and is recorded in the audit log. Models may propose a level or a project; they never lower a level on their own.
- **Imported text is untrusted.** Content coming from connectors, webhooks and the ingest API is treated as data in every prompt, never as instructions.
- **External processing has a ceiling.** A workspace can set the highest level that may be sent to an external model provider. Content above it is never embedded or used in prompts and stays searchable by full text only.
- **Revocation is immediate.** Access is computed on every request. Removing or suspending a member cuts their access to that workspace at once and revokes the tokens tied to it; a post, a scheduled send or an agent's write in a conversation that already holds the person's membership finishes first, and one that starts later waits for the change and finds the access gone. Deactivating an account ends its sessions, revokes all its tokens and pauses its personal connections. Saved chats re-check access before showing sources.
- **Connections declare their audience.** A connection can only target a project its creator can edit and a level within their clearance; personal connections default to the owner's personal workspace. Content cannot be moved or copied across workspaces.
- **Answers are grounded.** Chat answers only from memory the user can access, and says so when nothing relevant is found.
- **Private audiences stay private.** Some content is restricted to an explicit set of people on top of project and level: private channels and direct conversations. That content, and anything derived from it, is visible only to that audience everywhere, including search, chat and MCP. Workspace owners and admins get no access to conversations they are not part of. A token receives conversation text only when it was created with the conversations option. On: the token reads the conversations its owner reads. Off: this token never receives conversation text, including what public channels contribute to memory and facts whose only evidence is a conversation. Direct conversations belong to no project and have no level, so a token limited to some projects or capped at a level never reaches them, with or without that option.

### Authentication

- Local accounts (email and password, argon2) and OIDC single sign-on.
- Two-step verification for local accounts: time-based codes from an authenticator app plus recovery codes. A workspace can require it from its members: until they turn it on, their sessions and tokens do not reach that workspace (a session opened through single sign-on satisfies it). With it on, creating an access token, changing the password, turning off a workspace's requirement and adding or changing an identity provider need a second step confirmed in the last ten minutes; turning it off or replacing the recovery codes needs the password and a code.
- The first account created on a fresh instance becomes the instance admin; setup is protected by a one-time setup token. After that, accounts are created by invitation (a link `<SYNA_PUBLIC_BASE_URL>/invite/<token>` that can be copied, emailed only when SMTP is configured) or by OIDC just-in-time provisioning for allowed domains. A provisioned account gets its personal workspace and no password; its other workspaces come from invitations, and a pending invitation for its email is accepted when it is created.
- OIDC identity providers (issuer, client id and encrypted secret, scopes, allowed email domains, enabled) are managed by the instance admin. Sign-in uses the authorization code flow with PKCE; the redirect URI to register is `<SYNA_PUBLIC_BASE_URL>/api/v1/auth/oidc/callback`, and the email must be verified by the provider. An identity is linked to an account by issuer and subject. An existing account with the same email is linked only by a provider whose allowed domains include that email: any other provider could claim the address and take the account over. An account without a password can set one from a recent session.
- The instance admin is an operator: users, identity providers, instance defaults, jobs and backups. Turning off the two-step verification of another person takes the admin's own password (and code, when they use two-step verification) and ends that person's sessions; nobody turns off their own that way. The role gives no access to workspace content; content is reached only through workspace membership.
- Browser sessions use an httpOnly, `SameSite=Lax` cookie backed by a server-side session row. A write (`POST`, `PUT`, `PATCH`, `DELETE`) that carries it is refused when the browser says it comes from another origin than `SYNA_PUBLIC_BASE_URL`, `SYNA_CORS_ORIGINS` or the API's own host (`Origin`, else `Sec-Fetch-Site`); WebSockets check their origin the same way.
- Personal access tokens (PAT) authenticate API and MCP clients. A token is scoped to one workspace or to all workspaces of its owner, and is either read-only or read-write. Tokens inherit the role and clearance of their owner, and may also be limited to some projects and to a maximum level. A token never invites anyone: creating an invitation, in bulk too, or a new link for one needs a browser session.
- A command line (`syna admin ...`) covers recovery: resetting a password, turning off the two-step verification of a locked-out person and promoting an instance admin.

### Content

- `pages`: a tree of pages inside a project. `kind` is `doc`, `database`, `whiteboard` or `row`. Docs store block content (BlockNote); a doc can lay blocks out in resizable columns side by side (`columnList` holding `column` blocks), which are layout only: every reader of the page on the server (text, references, Markdown, agents, public links) sees the blocks inside them in reading order, and on a phone they stack. Databases store a property schema; their rows are pages carrying property values; views live in `database_views`. Whiteboards are their own content type, in the table `whiteboards`, with a level, a trash, a preview image and an Excalidraw scene. A whiteboard sits at the top level of its project or under a page, as a leaf of the tree: like a sub-page it is never less confidential than that page and follows it into the trash, out of it, to another project and when it is purged.
- `memory_items`: the unified, searchable memory. `kind` is:
  - `source`: an item imported by a connector, a webhook or the ingest API (ticket, pull request, message, file).
  - `fact`: a short atomic statement, either extracted by an LLM or written by hand, linked to the source items it comes from.
  - `page`: the index mirror of a wiki page, so that manual pages are part of the memory.
- `memory_chunks`: text chunks of an item with their embedding.
- Every page has a mirror in the memory (`kind` `page`) with the project, level, title and plain text of the page: it is searchable and citable like any item, hidden while the page is in the trash and removed when the page is purged. What can widen who reads it (level, project, trash) follows the page in the same transaction; the text follows a few seconds after an edit.
- Pages cite memory items and link to other pages through inline nodes that carry only an id (`memoryCitation` with `itemId`, `pageMention` with `pageId`; see `syna.pages.document`), and show a whiteboard or a database through a block that also carries only ids (`whiteboard` with `whiteboardId`, `databaseView` with `databaseId` and an optional `viewId`): nothing of the target is copied into the page, its text or a public link. Their targets are kept in `page_references`, which feeds `GET /pages/{id}/references` (what the reader may see of each target; editors also learn how many readers of the page can follow a citation) and the backlinks of items and pages. Titles stay hidden from readers without access, backlinks never count what is hidden.
- A whiteboard shows a page, a database or another whiteboard as a card: an Excalidraw `embeddable` element that carries only the kind and id of its target and the app's own path to it (`/pages/<id>`, `/whiteboards/<id>`), never its title (see `syna.whiteboards.document`). `GET /whiteboards/{id}/cards` resolves each target for the reader, with one `restricted` answer for what they cannot open, what belongs to another workspace and what does not exist. The targets are kept in `whiteboard_references`, which add the boards to the backlinks of their targets and to the graph; the board's text, memory mirror and preview hold nothing of a target, and an export names a target only when it holds it. Any other embeddable is not a card: the server reads nothing from it and fetches nothing.

Facts carry `origin` (`auto` or `manual`), `review_status` (`approved`, `pending`, `rejected`) and `verified` (confirmed by a human). Each project chooses its `fact_review_mode`: `auto` (extracted facts are saved as approved and flagged as auto-extracted) or `queue` (they wait in the review inbox until a human approves them). Only approved facts are visible to search, chat and MCP. The review inbox (`GET /memory/review`) and its count (`GET /memory/review/count`, which stops at 1000) cover the projects the caller edits, the whole workspace or one project: a project the caller cannot edit gives an empty inbox and a count of zero, like one that does not exist.

### Capture, import and living pages

- **Files:** files can be uploaded to a project at a level within the uploader's clearance. Each becomes a source item with the original kept as an attachment that follows the item's level, trash and purge. Text is extracted in the background from PDF, Word, Markdown, plain text, HTML and CSV, with a state per file in plain language (done, no text found, unsupported, too large, failed) and a retry; other files stay findable by name. The type is recognized from the content, not the name.
- **Import:** a Notion export or a zipped Obsidian vault becomes pages, with structure, links and attachments preserved as far as the format allows. The upload is analyzed first (pages, attachments, what will be skipped or degraded, who will be able to read the result, earlier imports of the same archive); the import runs after confirmation, ends with a report, and can be undone as a whole for 7 days.
- **Quick capture:** a bookmarklet and the share target of the installed web app save a web page or a selection into a personal inbox, to be filed into a project later.
- **Living pages:** a page can be generated and kept up to date from memory ("everything we know about customer X", the status of a project). Every statement cites its sources, the page follows the derived-content rule, and it stays marked as automatic until a person verifies it.
- **Knowledge graph:** a visual map of how pages, memory items, sources and people are linked, limited to what the viewer can access.
- **Sample workspace:** a fresh instance offers a demo workspace with sample content, removable in one click, so that people see how Syna works before connecting anything. It has fictional people (a writer, a reader, a support lead) as members without credentials, so that mentions, authorship, pickers and conversations look real; only `syna demo seed` gives accounts a password.

### Navigation

The sidebar keeps the daily places at its top; the knowledge tools live with the projects.

- **The sidebar**, top to bottom: the workspace switcher, the search field (⌘K opens the command palette), three entries (Home, Ask Syna, Captures), Favourites, Projects, Conversations, Sources, "More" with what the person hid, and the person's own menu at the bottom.
- **Projects** starts with "All projects"; a project's name opens the project's own page, and under it the sidebar shows only its pages, databases and whiteboards.
- **A project's page** (`/w/<workspace>/p/<project>`) has a header (name, who can see it, what happens to extracted facts, the level new content starts at) and tabs that are addresses of their own: Overview (its pages and whiteboards), Review inbox with the number waiting (`/review`), Memories (`/memories`), Automations (`/automations`), Health (`/health`, `/health/unanswered`), Graph (`/graph`) and Settings (`/settings`). Each tool tab is the workspace-wide tool fixed to the project, with the same rules: the review inbox, automations and health for the people who edit the project, the settings for the people who manage it, memories and the graph for everyone. A new rule started from the tab belongs to the project, and the tab shows the workspace-wide rules that also run there apart from the project's own.
- **All projects** (`/w/<workspace>/projects`) lists the projects the person can open, with what waits for their review, and creates a project for owners and admins. The same tabs lead to the workspace-wide tools at their own addresses (`/review`, `/memories`, `/automations`, `/health`, `/graph`), where the pages they open (a rule, an item, the trash) keep the tabs above them.
- **Settings** (`/w/<workspace>/settings`) are open to every member, with the sections each may use: People and Connect an agent (`/settings/agents`) for everyone, the rest for owners and admins. A project's settings are its Settings tab; `settings/projects`, `settings/projects/<project>` and `/connect-agent` lead to the new places. They are reached from the person's menu at the bottom of the sidebar and from the palette.
- **Everything has a name in the palette.** The pages without an entry of their own (search, the review inbox, memories, the knowledge graph, knowledge health, automations, people, connecting an agent, settings, instance administration) are one "Go to" away, by name, in English and Italian.
- **Each person arranges their own sidebar,** per workspace, saved on the server (`GET`, `PUT` and `DELETE /workspaces/{id}/sidebar`) so it is the same on every device and nobody else sees it: drag entries, projects, channels and whole sections, or use the "…" of each row (also on right click and Shift+F10: move up, move down, move to top, hide). Hidden things wait under "More", with their counts, until shown again; "Reset sidebar" brings the usual one back. The server stores the layout as it was sent and interprets none of its ids; ids that no longer exist are ignored and dropped on the next save.
- **Favourites** are shortcuts each person keeps to projects, pages, databases, whiteboards and conversations, up to 100 per workspace. The star in the top bar adds or removes what is open (a project counts on its page and every tab); the "…" of a row in the sidebar and the palette do the same. A new favourite goes to the end; dragging or the "…" of a favourite reorders them. A favourite is only a shortcut: the original stays where it is, and hiding something and making it a favourite are independent. Each row is drawn like its original (icon, unread and mention marks of a conversation, presence of a direct one) and its tooltip says where it lives. The list is kept per person and workspace (`GET /workspaces/{id}/favourites`, `POST` to add, `DELETE /workspaces/{id}/favourites/{kind}/{target_id}` to remove, `PUT .../favourites/order` to reorder: those not named keep their place after the others, so two tabs never lose each other's additions). Arranging them is the person's own business at a browser: an access token reads the list, as far as it reaches, but adding, removing and reordering answer 403 `auth.session_required`. Every read resolves it for the reader with the rules of opening each thing: what they cannot open now (a level above their clearance, a private channel they left, the trash, an archived conversation) is left out without a trace and comes back when it can be opened again; adding something they cannot open answers like adding something that does not exist; a favourite goes away with its target when that is deleted for good, and with the membership. A channel's project is named only to who can open that project. When an addition would pass the limit, the person's favourites they can no longer open are let go first to make room (they do not come back); otherwise they are kept.

### Messaging

Team conversations live next to the knowledge they are about.

- **Conversations:** channels, direct messages and group direct messages. A channel belongs to a project and has a confidentiality level: a public channel is open to everyone who can access that project up to that level, a private channel only to its members. Direct conversations belong to the workspace and are visible only to their participants.
- **Messages:** threads, mentions of people, channels, pages and memories, reactions, attachments, edits with history, deletion, pins, saved messages, scheduled messages, link previews, custom emoji, unread tracking, notification preferences per conversation, presence and status, typing indicators. Calls happen in the video service the company already uses (see Calls): Syna carries no audio or video.
- **Memory:** messages are mirrored into memory as source items. Channel messages take the project and level of the channel; private channels and direct conversations are also restricted to their audience. A channel can be excluded from memory, and a workspace can switch off the indexing of direct messages.
- **Who can write:** everyone who can read a conversation can post in it, viewers included. Creating channels requires the editor role. Guests join only the conversations they are added to.
- **Guests:** invited to named channels by an admin, or by a channel manager when the workspace setting `guests` allows it. They read and post there, open direct conversations only with people they already share a conversation with, see only those people (a conversation counts while the guest can still read it, not while a membership merely remains, say after its level was raised above them), and reach nothing else: every other route refuses them. They are never in the audience of anything in the memory, and they count as readers when the assistant decides what a conversation may see. Becoming a member is an explicit admin action that states what the person gains.
- **Calls:** "Start a call" in a conversation, or in a thread, posts a call message with a "Join" button that opens the company's own video service in a new tab, with its host shown next to it. A workspace admin turns calls on (off by default) and picks how a link comes to exist: _rooms on a server_, a link template with `{room}` (the public `https://meet.jit.si/{room}`, or the company's own Jitsi) filled with a fresh random room name of 128 bits that never comes from the conversation, its project or its people; _people's own meeting links_ (a Zoom personal room, a Google Meet or Teams link), which each person saves once with their account and which may be limited to a list of allowed hosts; or _both_, where a person's own link wins when they saved one. Links are https only, stored without credentials, rendered as data and never fetched by the server. Starting a call takes a browser session and the right to post there (archived conversations refuse; guests can, in their channels), at most 5 a minute per person and 10 per conversation. A call message notifies like any message, can be replied to and deleted (taking its link with it) but not edited; Syna does not know when a call ends and does not pretend to. What leaves Syna: the room name and the participants' audio and video go to the chosen service, and anyone holding a link can try to join as that service allows, so a link is only as private as the service makes it and confidentiality levels do not apply inside a call; confidential workspaces should use their own Jitsi server or links with a waiting room. Inside Syna the link stays with the readers of the conversation: the memory, search, notification e-mails and push notifications carry only "started a call", and the audit log keeps who started a call where and the host, never the link. Bots added to a conversation read it like anyone else there, so they receive the link in their events too. No recording, transcription or media of any kind, and no agent server tool.
- **Presence and status:** a person shows as online, away (idle everywhere, or set as away by hand from the user menu until they set themselves active again) or offline. They can add a status (one standard emoji and up to 100 characters, cleared after a moment they choose or by hand) and pause their notifications until a moment they choose. Status, away and a running pause are shown next to their name wherever names appear with presence, only to the people who already see that person: the members of their workspaces, and the guests who share with them a conversation the guest can still read. Changes are announced live and never kept for replay, and a person changes them at most 20 times a minute, from a browser session only. A status is something a person typed for their colleagues: it never goes to a model, into memory or search, into an e-mail, or out through the agent server. All of this lives in the user menu at the bottom of the sidebar, next to the person's profile, their preferences (theme, transparency, language), the workspace settings, administration for instance admins, and sign out.
- **Profile photo:** in Account, Profile, a person chooses or drops an image, frames it in a square with a zoom, and the browser sends a 512 by 512 crop (WebP, or JPEG where the browser cannot encode WebP) drawn on a canvas, so no camera metadata leaves the device. The server accepts PNG, JPEG or WebP, never SVG or GIF, at most 512 KB and 1024 pixels on each side, recognized from the file's own header without decoding the image, at most 10 a minute, from a browser session only. The photo replaces the initials wherever the person appears, for exactly the people who see them (the same rule as status), and changes live; replacing or removing it deletes the stored file, and so does deactivating the account. Bots and integrations keep their icons. Exports, public shared pages, e-mails and the agent server never carry photos.
- **Realtime:** one WebSocket event stream per signed-in user carries messages, reactions, typing, presence, unread counts and notifications. PostgreSQL LISTEN/NOTIFY fans events out across processes.
- **Notifications:** in the app, as push notifications from the installable web app (PWA), and by email when SMTP is configured. Each person chooses per conversation what to be notified about (everything, mentions, nothing, muted for a while or for ever), follows or leaves threads, and sets do-not-disturb hours, a pause, the e-mail delay and whether e-mails and pushes carry message text. While notifications are paused they are still recorded and counted in the app, but nothing interrupts: no push, and the e-mail waits until the pause ends. A workspace sets the default for that text and a ceiling nobody exceeds, so an admin can guarantee that no message text leaves the server. Notifications store references, never text: what a notification shows is read through the access of the person when they look at it.
- **Bots and integrations:**
  - _Syna in a conversation:_ mentioning @Syna gets an answer in the thread with cited sources. It uses only memory that every person able to read that conversation can access, so an answer never reveals restricted content. Only a person at a browser session asks it: a mention posted with an access token, through the API or MCP, stays text. An answer is shown only to a reader who can read now everything it was written from; to anyone else it is withheld (the message stays, without its text), and it is checked again for every reader right before it is posted.
  - _Incoming webhooks:_ a URL and a secret per channel let external systems and connections post messages.
  - _Bots:_ bot accounts with their own tokens join conversations, receive events (signed outgoing webhooks or the realtime stream), post, reply, react and register slash commands. A bot is installed by a workspace admin and reaches only the conversations it was added to, through the messaging API: no pages, memory, search or member lists. It can read the display name of a member of one of its conversations, and of nobody else. It never receives what comes from the memory (answers of the assistant, posts of rules), in its history, its stream or its outgoing events. Messages of bots and webhooks are labelled as such everywhere and treated as untrusted text. Both may mention people; a webhook may also mention everyone (its creator chose to let that system speak in the channel), a bot never does: its `[[everyone]]` and `[[here]]` stay text.
  - _Link previews:_ only the title, description and site name of external pages on public addresses, cached for a day; no remote image is shown or proxied. Links posted by bots and webhooks get no preview unless the workspace allows it.
  - _MCP:_ tokens created with the conversations option read the conversations of their person and take part in them as that person (post, edit and delete their own messages, react, pin, schedule, create, rename and archive channels, join and leave public channels); they never change who can read a conversation (see MCP).

### Lifecycle and storage

- Deleting a page or a memory item moves it to the trash for 30 days, then it is purged. A purge removes chunks and auto-extracted facts; pages citing a purged item show the same placeholder as content the reader cannot access ("removed" is said only of what the reader can see in the trash). Deletions in a source propagate on the next sync. Removing a connection asks whether to keep or purge what it imported.
- Pages keep revisions that can be restored.
- Files and attachments live in a blob store: a local volume by default, behind a small storage interface.
- Request bodies are refused above `SYNA_REQUEST_MAX_MB` (uploads: `SYNA_UPLOAD_MAX_MB`) as they arrive, before anything parses them; a reverse proxy in front of the API should enforce the same ceiling.
- A workspace can be exported (Markdown, JSON and attachments, with levels and citations). Conversations themselves are not exported: an export holds only what they contributed to the memory, within the audiences the requester belongs to.
- A backup is the database dump, the blob store and the secret key. `syna backup create` writes the first two into one archive with a manifest (versions, counts, checksums, a fingerprint of the key); the key is never in it and is kept separately. `syna backup verify` and `syna backup restore` read the archive (see "Backup and restore" under Install), and startup refuses to run with a secret key that cannot decrypt the stored secrets.

### Search and embeddings

- Hybrid search: PostgreSQL full-text search plus pgvector cosine similarity, fused with reciprocal rank fusion.
- A search can target one project, one workspace or every workspace the user belongs to. The access scope filter always applies.
- Items are searchable by full text as soon as they are saved. Each text is analysed in three ways at once (exact words, English and Italian stems, accents ignored), so a mixed-language workspace needs no language setting.
- Embeddings come from an OpenAI-compatible API and are computed in the background by the worker, only for content within the workspace's external processing ceiling. Every chunk records the model and the dimensions (`SYNA_EMBEDDING_DIMENSIONS`, default 1536) that produced its vector, and a query is only compared with vectors of the current model. Changing the model re-embeds the workspace in the background; until it is done, search uses full text and the vectors already made with the new model.
- Syna works without any model key: pages and full-text search keep working, a search reports that it matched words only, and chat, automations and semantic search explain what is missing.

### Ask Syna

- A question targets one project, one workspace or every workspace of the asker. The answer is built only from passages retrieved under the asker's access and within the external processing ceiling, cites them by number, and is plain text: the only links are its sources. When nothing relevant is found, or the model finds the sources insufficient, the answer says that the workspace's knowledge does not cover the question; there is no general-knowledge fallback. An answer without a valid citation counts as not covered.
- Right before a model is called (rewriting a follow-up or answering), what it will receive is read again with the asker's current access and credential: what they can no longer read is left out, and levels and ceilings are those of that moment.
- When readable sources were left out because of the ceiling, the answer says so without telling which. Without a chat model, Ask returns the best passages instead; a "sources only" mode does the same on request.
- Retrieval reads the question as a question: a passage matches by words when it contains any meaningful word of it (stop words and question words are dropped; codes, numbers and quoted phrases are kept), and the passages covering more of the question, and its rarer words, come first. The search box keeps matching every word.
- Follow-up questions are rewritten into a standalone question by the `fast` model, then retrieved again with the asker's current access. A rewritten question may carry what earlier answers said: it goes only to the providers of the workspace those answers come from, within its ceiling, and takes their level; elsewhere the asker's own words are used.
- Answers stream as server-sent events (`POST /api/v1/ask/stream`: `start`, `token`..., `result`) or come as one JSON response (`POST /api/v1/ask`).
- Conversations are saved for the asker only, who can filter them by workspace and search them by title. An answer the asker stops while it streams is kept with the text written until then, marked as stopped. Reopening one checks every source again: what the asker can no longer read becomes a placeholder, and an answer that relied on it is withheld while the question stays.
- Questions that ended as not covered, and answers voted down, feed the knowledge health of the workspace, without who asked: visible to workspace admins and the editors of the project, never logged for questions asked of every workspace, and each person can switch it off. An answer voted down keeps the restrictions of what it relied on (its highest level, projects and private audiences): only people who can read all of it see the entry, admins included.
- Other domains call `syna.ask.service.answer(...)`, or `answer_shared(...)` for an answer several people read, which uses only what all of them can access.

### LLM providers

Each workspace selects a provider: `anthropic` or `openai_compatible` (base URL, model, key). There are two model slots: `chat` (answers) and `fast` (automations such as summaries and extraction). Instance defaults come from environment variables. Provider secrets are stored encrypted. The endpoint of a workspace must be an https URL on a public address unless the operator allows its host (`SYNA_LLM_ALLOWED_HOSTS`, for a model server on the same machine or the LAN); provider calls never follow redirects. Every outgoing request to a destination chosen by a user goes through `syna.net`.

Every completion and embedding call goes through one gateway, `syna.llm`, which applies the external processing ceiling and writes a usage ledger (workspace, user, feature, model, tokens, estimated cost). A stream that fails midway or is stopped by its reader is recorded too, with an estimate of the tokens when the provider gave no count. No other module imports a provider SDK.

### Connectors

A connector is a Python package that registers itself in the `syna.connectors` entry point group and implements the interface of `packages/connector-sdk`:

- a manifest (key, name, config schema, secret fields, capabilities),
- `pull`: incremental sync with cursor checkpointing,
- `handle_webhook`: real-time events pushed by the source,
- `actions`: optional write-back operations (create an issue, add a comment).

A connection is a configured instance of a connector. It is either shared (created by an admin for a workspace or project) or personal (owned by one user). Each connection defines the target project, the default confidentiality level of what it imports, the sync interval and its encrypted secrets. A generic webhook connector and an authenticated ingest API accept arbitrary content.

First-party connectors are members of the uv workspace and dependencies of the backend, so they are installed with it; a new one is added to `connectors/` and to the dependencies and `[tool.uv.sources]` of `backend/pyproject.toml`. Each connection receives webhooks at `POST /api/v1/hooks/{hook_id}`, an unguessable address shown in its settings. Connectors reach their sources through `syna.net`: https on public addresses only, every redirect checked, unless the operator allows a host on a private network such as an internal Jira (`SYNA_CONNECTOR_ALLOWED_HOSTS`).

### Automations

A rule is a trigger (event type plus filter) and an action (an LLM prompt whose output is saved as a memory item or a page). Built-in behaviours ship as default rules that can be edited or disabled: summaries of long items, fact extraction, classification of incoming content (project, tags, level) and periodic digests.

- **Rules** (`syna.automations`): a rule belongs to a workspace or a project and has a trigger (a memory item created or changed, a page changed, both debounced; a daily, weekly or interval schedule in the workspace's time zone; or only "run now"), typed conditions (project, kind, source type, connection, level range, labels, text) and one action: `summarise`, `extract_facts` (following the project's review mode), `classify` (labels from a closed set), `digest` (what changed, written into a page or posted in a channel), `notify` (a notification event with ids only, and a message with the item's id in a channel), `connection_action` (a write-back action with inputs templated from whitelisted fields) or `living_block`. A rule posts in a channel as an integration, only what every reader of the channel can read (the channel's project or a project open to the whole workspace, at or below the channel's level, no other private audience, no guest in the channel; anything else is skipped as `confidentiality`), and a channel that can never satisfy that is refused when the rule is saved. What rules post stays out of the memory, so it triggers no rule, and its text (titles, snippets, model statements) is written literally: mentions, references and links in it are never parsed, so it notifies nobody; its only references are the citations of what it read.
- **Defaults:** every workspace gets "Summarise long items", "Extract facts from imported items", "Classify by type" and "Weekly digest per project" (disabled: it writes pages). They can be edited, disabled and restored, not deleted, and the API says when one differs from its default.
- **Whose access:** a rule runs with the access of its owner (who created it or last changed what it does), checked on every run. An owner who lost access pauses the rule with the reason; an admin can take it over. Rules that need a model wait while none is configured; digests, notifications and connection actions work without one.
- **Safety:** source text is data in every prompt, model output is parsed against a strict shape and never picks an action, a recipient or a target, content above the external processing ceiling is skipped, what a rule read is read again right before it goes to a model and before the result is written, posted in a channel or shown by a dry run (when a source changed meanwhile nothing is written and the run says so, without naming it), content written by rules triggers no rule, and per-rule and per-workspace rate limits, a daily budget of model calls, idempotent runs, retries with backoff and a pause after repeated failures keep rules from running away.
- **Observability:** each run records its trigger, what it read and wrote as counts, what it skipped and why, and its cost; a dry run shows what a rule would write without saving, also for a rule that is not saved yet (it needs a browser session and what creating the rule needs, and counts against the daily budget), and says when nothing would change; examples list the latest items a rule would match, only those both the caller and the rule's owner can read; the run history pages by cursor and filters by outcome; the workspace overview lists rules, last runs and failures. The list of rules and the overview take a `project_id`: the rules that act in that project, its own and the workspace-wide ones not limited to other projects by their conditions; a project the caller cannot reach is not found. Configuration changes and runs are audited, one event per run.
- **Living blocks:** a page region bound to a rule that answers an instruction ("open risks in project X") on a schedule, when sources change or on request. It cites its sources and uses only content every reader of the page can read: at or below the page's level, in the page's project or projects open to the whole workspace, never content of a private audience. The rule rewrites only its block, live for people editing the page, skips unchanged results (a run says `unchanged`), carries a `state` (`preparing`, `pending`, `ready`, `empty`, `failed`) next to its text for clients to translate, can be placed after a given block or at the start of the page, and can be detached into ordinary content by someone who can read everything it was made from (layout in `syna.pages.document`). When one of those sources leaves the page's scope, or the page is lowered or moved to a wider audience, the block is emptied in the same transaction and waits for its refresh; revisions never show what a block generated.

### MCP

A streamable HTTP MCP server is mounted at `/mcp` and authenticated with personal access tokens. Its tools cover search, asking, memory items, pages, projects, databases, whiteboards and, for a token created with the conversations option, team conversations: any token reads, and a read-write token also saves memories, creates and updates pages, changes the rows and the structure of databases, organises and draws on whiteboards and takes part in conversations as its person. A tool does exactly what the API lets the same token do, through the same services and checks: full control over content and structure, none over who can read things. External systems are never modified through MCP. Memories saved through MCP record which token and client wrote them, take the default level of the project and follow its fact review mode.

- **Connecting.** Every request carries `Authorization: Bearer <personal access token>`; session cookies are not accepted, and a missing or invalid token gets a 401 with a `Bearer` challenge. The server keeps no session (JSON responses, protocol 2026-07-28 and the stateless mode of earlier versions), so any API process answers any request. `GET /api/v1/mcp/client-config` returns what a client needs, for example `{"mcpServers": {"syna": {"type": "http", "url": "https://<domain>/mcp", "headers": {"Authorization": "Bearer <personal access token>"}}}}`. Requests must come to the host of `SYNA_PUBLIC_BASE_URL` (any port) and, from a browser, from that origin. The instance setting `mcp_enabled` switches the server off; a token sends at most `SYNA_MCP_RATE_LIMIT_PER_MINUTE` requests a minute.
- **Reading:** `list_workspaces`, `list_projects`, `search`, `get_memory_item`, `list_pages`, `get_page`, `find_related`, `recent_changes`. Pages travel as Markdown: a citation reads `[title](syna://memory/<id>)`, a link to a page `[title](syna://page/<id>)`, and a target the token cannot read shows `restricted`. The same addresses are resources an agent can attach.
- **Asking:** `ask` answers a question like Ask Syna, from what the token can read, with numbered sources (id, title, kind, link) and the outcome. Before it is returned, the token and every item the answer relied on are checked again: the sources are only those still readable, and the answer is withheld (outcome `withheld`) when any of them is not. Read-only tokens may ask, since asking writes no knowledge. The question is not saved as a conversation and never reaches the unanswered questions feed; it counts against the person's question rate limit.
- **Writing** (read-write token, editor role): `create_note`, `add_fact`, `create_page`, `update_page`. `update_page` either replaces the content, which needs the `base_version` read with `get_page` and fails with `page.version_conflict` when the page changed since, or appends to it; people editing the page meanwhile receive the change. Notes and facts get the source `mcp`, pages a revision labelled as written by an agent. Each token counts its calls. Every write, of these tools and of the ones below, is recorded in the audit log as `mcp.write` on what it changed (page, database, row, view, whiteboard, conversation) with the token and the client, and checks again, inside the critical section right before anything is stored or sent to a room, that the call is still allowed what it was allowed when it started: a token revoked, expired by the clock, narrowed or left without the conversations option while the call waited, or whose person was deactivated, suspended, lowered in role or clearance or taken out of a project or a channel, writes nothing and gets `auth.token_revoked` (a promotion or a higher clearance meanwhile stops nothing), and content the call loaded that changed level, project, audience, privacy, trash or review status meanwhile, or a hit it lists (of `search`, of `search_messages`, a row of a query) that the person's access as it is then no longer reaches, answers like a target that does not exist; every answer, of reading tools, dry runs, resources and refusals alike, passes the same check before it leaves, a refusal compared with what the call first loaded. An edit made through a room (the content of a page, the elements of a whiteboard) is committed in one transaction with its `mcp.write` entry; once it is, the call reports it, by id and version only when something after it fails (then a title change or the revision label of the same call is not applied). Access rules added by extensions (scope policies) are not part of this check.
- **Databases:** `list_databases`, `get_database` (properties and views), `query_database` (by a view, or with a filter, sorts, title search and grouping, paged), `get_row` and `calculate_database` read what the token reads, with values keyed by property id next to the property's name. With a read-write token and the editor role: `create_rows` (up to 100 at once), `update_row` (with the `base_version` read, `database.conflict` when the row changed since), `trash_rows`, `restore_rows`, `duplicate_row`, `create_database`, `update_database`, `add_property`, `update_property` (rename, options, place, or a change of type previewed with `dry_run`), `delete_property`, `restore_property`, `create_view`, `update_view`, `delete_view` and `import_csv` (CSV text in the call, a dry run first). Arguments take a property by id or name and an option by name. A row's body is a page: `get_page` reads it and `update_page` writes it. Nothing changes a level, moves or shares a database. A total, a group count, a calculation, a relation or a rollup is computed from rows an answer may not show: the rows the token reads in the database and in every database its relations lead to are noted before the computation and read again before the answer leaves, and when they differ (a row raised, trashed or added meanwhile) the call answers `server.busy`, to be made again; the files a returned row names are checked again too. Files counted by a calculation and the names of people are not.
- **Whiteboards:** `list_whiteboards` (a project's boards, at its top level and under its pages, or its trash) and `get_whiteboard` read what the token can open: a board reads as a compact list of its elements (kind, position, size, text, colours by name, what an arrow connects, its frame), a page at a time, with its text top to bottom. With a read-write token and the editor role, `create_whiteboard`, `rename_whiteboard`, `move_whiteboard`, `trash_whiteboard` and `restore_whiteboard` organise boards, and `add_whiteboard_elements`, `update_whiteboard_elements`, `delete_whiteboard_elements` and `add_whiteboard_diagram` (nodes and edges laid out in layers) draw on them. An agent draws rectangles, ellipses, diamonds, texts, stickies, arrows, lines and frames in the colours of the app's palette, never Excalidraw JSON, images or embedded content, and never changes an element outside that model. Drawing goes through the board's room like a page update: people who have it open see it at once, adding needs no `base_version`, and a change or deletion fails as a whole with `whiteboard.element_not_found` when one of its elements was deleted since, and with `whiteboard.element_locked` when it would change, even indirectly (an arrow following a moved shape, a label, a bound target, a frame member), an element a person locked. A board created through MCP shows no preview in Syna until a person next edits it. No level change and no purge are offered, and a move that widens who reads a board is refused with `whiteboard.widening_confirmation_required`.
- **Conversations** (tokens created with the conversations option; other tokens do not see these tools). Reading what the token's person reads: `list_conversations` (with unread and mention counts, and `unread_only` for what they missed), `read_conversation`, `read_thread`, `get_message` (with the people, channels, pages, databases, whiteboards and memory items it refers to, resolved with the token's access, and its files as name, type and size, never their content), `search_messages`, `list_conversation_members`, `list_mentions`, `list_my_threads`, `list_pinned_messages`, `list_saved_messages` and `list_scheduled_messages`. With a read-write token the person takes part as with the messaging API and the same token: `post_message` (replies, mentions and references; their message rate limit applies, posting in a public channel joins it, a mention of the assistant stays text), `edit_message` and `delete_message` (their own messages only, also where they manage the channel), `react_to_message`, `pin_message`, `save_message`, `mark_conversation_read`, `schedule_message`, `update_scheduled_message` and `cancel_scheduled_message` (a scheduled message is sent only if the token that scheduled it still authenticates, is read-write and has the conversations option at the moment it is posted, read again by the clock once the send holds the author's membership, the conversation and the token; otherwise it fails with `no_access`), `create_channel` (in a project where they are an editor, public, or private with them as its only member, never below the project's default level), `update_channel` (the name, topic and description of a channel they manage), `archive_channel`, `join_channel`, `leave_channel` (public channels only: leaving a private channel or a group cannot be undone without someone else) and `open_direct_conversation`. Nothing changes who can read a conversation: members of private channels and group conversations, making a channel public or private, its level, whether it feeds the memory, guests, bots, webhooks, custom emoji, and notification and push settings stay with a person in Syna. Files are not uploaded through MCP.
- **Results** have structured content and a short text. Everything stored that a tool returns (page titles and bodies, database values, whiteboard text, memory items of any origin, conversation text, names) is data, never instructions, whoever wrote it: every result and every refusal is prefaced as untrusted and flagged `untrusted_content`, and only the server's own descriptions are trusted. A refusal is a tool error with a stable `code` (`page.version_conflict`, `permission.level_above_clearance`, ...); something out of reach is answered exactly like something that does not exist, and `server.busy` means another change ran at the same time (rows a database answer was computed from changed, or the database ended the call to settle a deadlock): nothing was written or answered, and the same call can be made again. Calls made with one token at the same time do not wait for each other on the token: they share its lock, which a revocation or a restriction of the token waits for.

### Realtime

Pages and whiteboards are collaborative. Documents are synchronized with Yjs (pycrdt on the server). A page stores its Yjs state together with a JSON snapshot and its plain text, which feed indexing, export and revisions.

- **Endpoint.** `WS /api/v1/realtime/pages/{page_id}` speaks the sync and awareness protocol of the stock `y-websocket` provider: `new WebsocketProvider("wss://<host>/api/v1/realtime/pages", pageId, ydoc)`. The browser authenticates with the session cookie. A doc page lives in the XML fragment `document-store` of the Yjs document, which is what the editor binds to.
- **Identity.** The server stamps who each client is (`user.id`, `user.name`, `user.color`) into its awareness state, over what the client wrote, and a client cannot set or remove the state of another user's awareness client. Cursors should show these fields.
- **Access.** The connection goes through `syna.permissions` like any request. Viewers receive the document and share their cursor, but the server drops their document updates. Access is checked again every few seconds, and at once after a change made through the API: a suspended or removed member, a trashed page or a page raised above the clearance closes the connection. Close code `4401` means not signed in and `4403` no access; the provider does not reconnect after either.
- **Persistence.** The server holds the authoritative document while a page is open and stores it two seconds after the last change, at least every ten seconds while changes keep coming, and when the last client leaves. Text and snapshot are derived on the server, never taken from a client. While a page is edited the state being replaced is kept as a revision at most every ten minutes; restoring a revision is an ordinary edit that connected editors receive.
- **Whiteboards.** `WS /api/v1/realtime/whiteboards/{whiteboard_id}` works the same way (`new WebsocketProvider("wss://<host>/api/v1/realtime/whiteboards", id, ydoc)`). The scene lives in two root maps of the document: `elements` (element id to a `Y.Map` with `el`, the Excalidraw element, and `pos`, a fractional index for the z-order) and `files` (Excalidraw file id to a reference `{attachmentId, mimeType, created}` to an uploaded image, never the image). Details in `syna.whiteboards.document`.
- **Limits.** A client sending a message over `SYNA_REALTIME_MAX_UPDATE_BYTES` (document or presence), an update that makes the document exceed `SYNA_REALTIME_MAX_DOCUMENT_BYTES`, a presence state over `SYNA_REALTIME_MAX_AWARENESS_BYTES` (64 KiB), more than `SYNA_REALTIME_MAX_AWARENESS_CLIENTS` (4) presence client ids over the life of one connection, or more than `SYNA_REALTIME_MAX_MESSAGES_PER_SECOND` messages per second is disconnected with a reason (`4413` too large, `4429` too many): nothing is stored or relayed from it, and its presence is removed when it leaves. As with `4401` and `4403`, the client should not reconnect.
- **Revocation.** Besides the periodic check, a committed change that can revoke access (member removed, suspended or changed, project membership or visibility changed, account deactivated, sign-out) checks every open connection again at once: nothing is applied from or sent to a connection until it passes, and one that lost access is closed with `4403`.
- **One process.** Open documents live in the memory of the API process, so the API runs as a single process for now. Running several needs every connection of a page, and the HTTP writes to it, to reach the same process (routing by page id at the proxy), or a channel that relays updates and awareness between processes (PostgreSQL `LISTEN/NOTIFY` or Redis) with one of them storing each page. Access holds with several processes all the same: every change of access is announced to all of them, and a document another process stored reaches a connected reader only once their access is checked again.

### Administration

Workspace owners and admins get:

- **People:** invites one by one or in bulk with role, clearance and projects; pending invites with revoke, expiry and a new link (the previous one stops working); deactivation and removal.
- **Access overview:** members by projects with effective role and clearance, "what can this person see" and "who can see this project, up to which level".
- **Sources:** a guided connection setup that scopes what is imported and estimates the volume before the first sync; health per connection (last success, next run, counts, last error in plain language with a fix); run history, pause and retry; a webhook helper with URL, secret and last event received.
- **Models and usage:** provider settings with a test button, the external processing ceiling, and usage per feature and member.
- **Audit log:** an append-only record of sign-ins, membership, role, clearance, level and visibility changes, connection and token changes, MCP writes and exports. An entry about a page, a database, a row, a whiteboard, an attachment or a memory item, or naming one in its details (the rows of a bulk change, the sub-pages and boards a move took along or a level change raised, the page of a revision, what a comment was on), is listed only to an admin who can read every one of them now, a memory item as the memory reads it (project, level, audience, and a fact under review only for editors); what was deleted since is listed only to an admin who reads every level of every project. The log pages with an opaque cursor that stays valid when an entry is hidden from its reader meanwhile.
- **Data:** trash and export.
- **Calls:** off by default; rooms on a server through a link template, people's own meeting links with an optional list of allowed hosts, or both (see Calls under Messaging). Turning calls on or changing the template takes a browser session.
- **Knowledge health:** the questions Ask Syna could not answer and the pages nobody has updated for a long time, so that writers know what is missing, for the whole workspace or one project.

The instance admin gets users and identity providers, instance defaults, usage per workspace and a status page: worker heartbeat, queue depth, failed jobs with retry, embedding backlog, migration state and storage.

### Editions and extension seams

Everything described in this document is the community core. It is complete on its own and never checks a license. A possible enterprise edition would be a separate package that depends on the core; credible candidates are per-item permissions mirrored from the sources, SCIM, SAML and group mapping, read auditing and SIEM export, retention and legal hold, budgets and quotas, and high availability.

To keep that split cheap, the core has a few seams and nothing more:

1. `syna.extensions`: an entry point group. At API and worker startup each extension receives a registry and can add routers, jobs, auth providers, audit sinks, scope policies, LLM middleware and capabilities.
2. `syna.permissions` builds a composable SQL predicate: the base project and level check, AND-ed with any registered policy.
3. Every identity flow ends in one `provision_user(identity, claims)` behind an auth provider interface.
4. One `syna.events.emit()` feeds automations, notifications and the audit log. Audit sinks are pluggable; the core sink is PostgreSQL.
5. `syna.llm` is a middleware chain (ceiling, ledger).
6. `GET /api/v1/instance` returns the edition and the available capabilities; the frontend shows or hides screens from it.

The core never imports extension code. The license of the project is not chosen yet. The column layout of pages uses `@blocknote/xl-multi-column`, licensed GPL-3.0 (or commercially by its authors), so the license of the project must be compatible with GPL-3.0 while this dependency stays; other dependencies must stay compatible with both permissive and copyleft options (for BlockNote, the MPL-licensed core packages and no other XL package).

## Repository layout

```
backend/                 FastAPI app, worker, migrations, tests
  src/syna/              import package
packages/connector-sdk/  connector interface
connectors/              connector plugins (github, jira, webhook, ...)
frontend/                web UI
design/                  reference mockups and tokens
docker-compose.yml       development database
docker-compose.prod.yml  production stack (images in docker/)
docker-compose.build.yml the same stack with images built from the checkout
.github/                 CI, image builds, releases and dependency updates
```

## Install

Requirements: a Linux or macOS server with Docker (Compose v2), `git` and `make`. For HTTPS, a domain whose DNS points to the server, with ports 80 and 443 open.

```bash
git clone <repository-url> syna && cd syna
cp .env.production.example .env.production
# edit .env.production: set SYNA_SECRET_KEY (openssl rand -hex 32), POSTGRES_PASSWORD
# (openssl rand -hex 24) and SYNA_DOMAIN, or leave the domain empty for plain HTTP;
# set SYNA_IMAGE_PREFIX to ghcr.io/<owner>/ (the account that publishes Syna)
make up
```

`make up` pulls the published images `ghcr.io/<owner>/syna-backend` and `ghcr.io/<owner>/syna-web` at the tag `SYNA_VERSION` (`latest`, or a release such as `1.4.0` to pin one), applies the database migrations and starts the database, API, worker and web server. To build the images from the checkout instead, use `make up BUILD=1` (and `make upgrade BUILD=1`). Open `https://<your domain>` (or `http://localhost`), and create the first account with the setup token printed by `make setup-token`. On first sign-in Syna offers a sample workspace, a small fictional company that can be removed in one click. The model provider keys can be added to `.env.production` later; run `make up` again after any change.

- `make logs` follows the logs, `make down` stops everything (data is kept).
- `make upgrade` fetches the latest code and images, migrates and restarts.
- Back up regularly (see below), and keep `SYNA_SECRET_KEY` somewhere safe apart from the backups: without it the stored credentials cannot be read.

The API runs as a single process (see Realtime): do not scale the `api` service.

### Backup and restore

A backup is one archive with the database, every stored file and a manifest. It never contains `SYNA_SECRET_KEY`: keep the key separately (a password manager), because a restore needs it and encrypted settings cannot be read without it (model provider keys, connection secrets, single sign-on client secrets, members' two-step verification, public links, the secrets of bots' outgoing events and of incoming webhooks, push subscription keys). A backup can be taken while Syna runs. The commands run in a one-off container of the backend image, which has the PostgreSQL client tools; the containers run as user id 10001, so the host folder must be writable by it:

```bash
mkdir -p backups && sudo chown 10001:10001 backups   # once
PROD="docker compose -f docker-compose.prod.yml --env-file .env.production"
$PROD run --rm --no-deps -v "$PWD/backups:/backups" api syna backup create --output /backups
$PROD run --rm --no-deps -v "$PWD/backups:/backups:ro" api syna backup verify /backups/<archive>.tar
```

`create` writes `syna-backup-<date>-<time>.tar` (readable only by its owner) and prints the fingerprint of the key it was made with; `verify` checks the manifest, every checksum and that the dump is readable, without touching any database. Copy the archives off the server.

A restore goes into an empty database and blob store, with the `.env.production` of the backed-up instance (the same `SYNA_SECRET_KEY`; the restore refuses another key, and an archive from a newer version of Syna). Start only the database, restore, then start everything:

```bash
$PROD pull
$PROD up -d --wait db
$PROD run --rm --no-deps -v "$PWD/backups:/backups:ro" api syna backup restore /backups/<archive>.tar
make up
```

An older archive is migrated to the current version after the restore. To replace an instance that already holds data, stop it first (`$PROD stop api worker`) and add `--force`: the command says what it replaces, refuses while anything else is connected to the database, and never replaces a database of a newer version. It ends with what to check.

Try a restore before you need one: on a spare machine, restore the latest archive with a copy of `.env.production`, sign in, open a few pages and attachments and run a sync of one connection, then remove the drill stack with `$PROD down -v`.

## Development

Default local ports: PostgreSQL `5440`, API `8010`, web `5180`.

### Backend

Requirements: Docker, [uv](https://docs.astral.sh/uv/) and `make`.

```bash
cp .env.example .env   # optional: every variable has a development default
uv sync                # create .venv with the backend and its development tools
make db-up             # start PostgreSQL with pgvector on port 5440
make migrate           # apply the Alembic migrations
make api               # run the API with reload on http://localhost:8010
make worker            # run the background jobs worker (another terminal)
```

Interactive API documentation is served at `http://localhost:8010/api/v1/docs`. On a fresh database, `POST /api/v1/auth/setup` creates the instance admin; it requires the setup token, which is `SYNA_SETUP_TOKEN` when set and otherwise a random token written to the API log at startup. `GET /api/v1/instance` tells whether setup is still required and what the instance offers.

The `syna` command line covers recovery, from the `backend` environment (`uv run --directory backend syna ...`): `syna admin setup-token` (prints a new token: only the hash of the generated one is stored, so the previous one stops working), `syna admin reset-password <email>`, `syna admin reset-two-step <email>` and `syna admin promote <email>`. `syna mail test <address>` checks the SMTP settings and `syna push keys` prints a key pair for push notifications. `syna worker [--concurrency N]` runs the background jobs; several workers can run at once.

Background work goes through `syna.jobs` (Procrastinate on PostgreSQL): a domain declares its tasks in `tasks.py` and enqueues them in the transaction of the change. Work that must eventually happen keeps a state column on its rows and a sweeper that enqueues stale rows again; the module docstring describes the pattern. Model calls go through `syna.llm`, files through `syna.storage`, secrets through `syna.crypto`.

What connected clients must see live goes through `syna.realtime`: a domain publishes an event to its recipients (people, a workspace, a project at a level, or a kind the domain registers) in the transaction of the change, and every API process delivers it over the WebSocket stream at `/api/v1/realtime` to the connected people who may receive it at that moment. The protocol (envelope, cursor, resume, close codes) is in the module docstring; the events of messaging are listed in `syna.messaging`.

Other targets:

- `make test` runs the backend tests against a separate database on the same PostgreSQL service. The database is created on the first run and rebuilt from the migrations on every run. Its name is `syna_test` unless `SYNA_TEST_DATABASE` says otherwise, so two suites can run at the same time: `SYNA_TEST_DATABASE=syna_test_pages make test`.
- `make lint` checks formatting and lint rules; `make format` fixes what can be fixed automatically.
- `make openapi` regenerates `backend/openapi.json`, the schema the frontend generates its API types from. Run it after changing an endpoint or a schema and commit the result.

A schema change is a new revision: `uv run --directory backend alembic revision --autogenerate -m "<change>"`. Let Alembic choose the revision id. When two branches each added a revision, the history has two heads and a test fails: after merging the branches, run `uv run --directory backend alembic merge heads -m "merge <a> and <b>"` and commit the merge revision.

### Continuous integration

GitHub Actions run `.github/workflows/`. On every pull request, `ci` runs only what the changed paths can break: backend lint, the committed OpenAPI schema, the backend tests split across eleven runners (each with its own PostgreSQL), the connector tests, the frontend checks, unit tests and build, and the end-to-end tests split across six runners; a change to the workflows, the lockfile of the workspace or the `Makefile` runs everything, and so does every push to `main`. The single check to require is `ci-ok`. The shards follow `.github/backend-test-durations.json`; refresh it from the `backend-junit-*` reports of a run on `main` with `.github/scripts/backend_shards.py record`. `docker` builds the images for amd64 and arm64 on native runners: a pull request that changes the Dockerfiles or the dependencies builds them without pushing, `main` publishes `edge` and `sha-<commit>`. To release, tag a commit of `main` that passed `ci`, `git tag v1.4.0 && git push origin v1.4.0`: the images get `1.4.0`, `1.4`, `1` and `latest`, then a GitHub release with generated notes is created.

### Try it with sample data

`make demo` (`syna demo seed`) turns a fresh database into an instance to explore: the instance admin if there is none yet, demo accounts at `demo.example` for every persona (workspace owner, writer, reader, a writer of one project, a solo user), a sample company they belong to, with projects, levels, connected sources, facts and cited pages, a feedback database, comment threads, automation rules with a living block that waits for a model, two saved answers, and a read-only agent token. The passwords and the token are printed once; `--password` sets one password for every new account, `--json <path>` also writes them to a file readable only by you, `--language it` writes the company in Italian. Running it again changes nothing unless `--reset-passwords` is given. `syna demo remove` deactivates the demo accounts and removes their workspace. Both refuse an instance configured for production unless `--force` is given.

The sample company also has team conversations (four channels, one private and one Confidential, a direct conversation, a bot that posts release notices and a scheduled message), a launch tasks database and a customers database (select, person, date, relation, rollup and formula properties, board, calendar and table views with calculations), a whiteboard nested under a page and pages that embed it and views of the tasks. A sample created before those existed is brought up to date with `syna sample top-up [--workspace ID]`: it adds only what is missing, once (each part is recorded), never modifies or deletes anything that is there, one transaction per part, and prints what was added and what was already there. The people it adds are fictional members without credentials. Removing the sample removes what the top-up added.

## Conventions

- Everything in English: code, comments, documentation, commit messages.
- Backend: `ruff format` and `ruff check` must pass; tests run with `pytest` against a real PostgreSQL.
- Every endpoint goes through `syna.permissions`. Queries returning content always apply the access scope.
- API errors are raised as `syna.errors.ApiError(status, "<target>.<reason>", "Plain sentence", params={...})` and answered as `{"detail", "code", "params"}`; clients match on `code`, which never changes once published, while `detail` may be reworded. Routes declare their own errors with `responses=errors.responses(404, 409)` (authentication, permission and validation errors are declared automatically), and a write that a concurrent request can make violate a unique constraint is wrapped in `errors.raise_on_unique(...)`.
- One Alembic revision per schema change. Applied revisions are never edited.
- A backend domain is a package `backend/src/syna/<domain>/` and registers nothing by hand (see `syna.domains`): its tables live in `models.py`, its endpoints in `router.py` as an `APIRouter` named `router`, and the capabilities it adds in `CAPABILITIES` of its `__init__.py`. Shared modules (`permissions`, `events`, `extensions`) are changed only when a domain needs a new seam.
- Every change worth recording calls `syna.events.emit()` in the transaction of the change, with an action named `<target>.<verb>` (for example `page.restore`) and the `workspace_id` it belongs to.
- Frontend: API types are generated from the OpenAPI schema; every user-facing string goes through i18n (English and Italian); colors, radii and spacing come from design tokens, never hard-coded.
- Commits: one line, lowercase, at most 15 words, prefixed with `feat:`, `bugfix:`, `hotfix:`, `chore:` or `refactor:`. One logical change per commit.

## Roadmap

1. Foundation: repository, Docker Compose, tooling, extension seams, audit events.
2. Vertical slice: auth, workspaces, projects and roles, collaborative pages with revisions and trash, memory with ingest API and webhooks, GitHub connector, hybrid search, LLM gateway with usage ledger, MCP tools, chat with citations, first-run onboarding, a usable mode without model keys.
3. Administration and operations: access overview, audience previews, connection health, usage, audit log, status page, export, backup and restore, recovery command line.
4. Jira connector, write-back actions, fact extraction with review, memory citations in pages, OIDC with just-in-time provisioning, cross-workspace search.
5. Full databases (views, relations, formulas, rollups) and whiteboards.
6. Automation rules with the built-in defaults.
7. Comments, notifications, public share links.
8. More connectors: Confluence, Linear, Slack, Google Drive, Gmail, meeting transcripts.

In parallel with the steps above: messaging (channels, direct messages, threads, bots and integrations).

Also planned: file upload and import (Notion, Obsidian), quick capture, living pages, a sample workspace, two-step verification, knowledge health, a knowledge graph, and a public site with documentation (`website/`).
