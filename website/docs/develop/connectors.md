---
title: Writing a connector
nav: Connectors (SDK)
description: How to write a connector with the Syna connector SDK, test it without a network, package it and add it to Syna.
---

A connector brings the content of an external source (an issue tracker, a chat, a drive) into the memory of a Syna workspace. It is a small Python package: it describes itself in a manifest, reads the source through the helpers of the SDK and hands back plain items. Syna does the rest: scheduling, storage, permissions, search.

You do not need to know the Syna core to write one. A connector never sees a database, a project or a confidentiality level. The audience of what it imports is decided by the connection an admin sets up in Syna (see [connections](../admin/connections.md)).

To use a connector that already exists, read [connectors](../connectors/index.md). To see a complete connector in use, read the GitHub connector in `connectors/github/`: it implements pull, webhooks, discovery and actions, and its tests show how each is exercised.

## Write your first connector

The example below imports saved links from an imaginary service called Bookmarks. It is complete: copy it, rename things, replace the API calls.

### 1. Create the package

```
syna-connector-bookmarks/
  pyproject.toml
  src/syna_connector_bookmarks/__init__.py
  tests/test_bookmarks.py
```

```toml
[project]
name = "syna-connector-bookmarks"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["syna-connector-sdk>=0.1,<0.2"]

# This is how Syna finds the connector: the name on the left is its key.
[project.entry-points."syna.connectors"]
bookmarks = "syna_connector_bookmarks:BookmarksConnector"

[dependency-groups]
dev = ["pytest", "pytest-asyncio"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.pytest.ini_options]
asyncio_mode = "auto"
```

### 2. Write the connector

```python
# src/syna_connector_bookmarks/__init__.py
from collections.abc import AsyncIterator

import httpx
from pydantic import BaseModel, Field, SecretStr

from syna_connector_sdk import (
    Capability,
    CheckResult,
    Checkpoint,
    Connector,
    Context,
    Event,
    Item,
    ItemDelete,
    ItemType,
    ItemUpsert,
    Manifest,
)

API = "https://api.bookmarks.example/v1"


class Config(BaseModel):
    collection: str = Field(
        default="all",
        title="Collection",
        description="Import only this collection. Keep 'all' to import every bookmark.",
    )


class Secrets(BaseModel):
    api_key: SecretStr = Field(
        title="API key",
        description="Create one in Bookmarks under Settings, API keys.",
    )


def next_page(response: httpx.Response) -> dict | None:
    page = response.json()["next_page"]
    return {"page": page} if page else None


class BookmarksConnector(Connector[Config, Secrets]):
    manifest = Manifest(
        key="bookmarks",
        name="Bookmarks",
        description="Imports saved links and their notes from Bookmarks.",
        version="0.1.0",
        config_model=Config,
        secrets_model=Secrets,
        capabilities={Capability.PULL},
    )

    def headers(self, ctx: Context[Config, Secrets]) -> dict[str, str]:
        return {"Authorization": f"Bearer {ctx.secrets.api_key.get_secret_value()}"}

    async def check(self, ctx: Context[Config, Secrets]) -> CheckResult:
        name = ctx.config.collection
        response = await ctx.request(
            "GET", f"{API}/collections/{name}", headers=self.headers(ctx), allow=(404,)
        )
        if response.status_code == 404:
            return CheckResult.failure(
                f"There is no collection named '{name}'.",
                fix="Check the spelling, or use 'all' to import every bookmark.",
            )
        return CheckResult.success(f"Connected. Collection '{name}' is readable.")

    async def pull(self, ctx: Context[Config, Secrets]) -> AsyncIterator[Event]:
        cursor = dict(ctx.cursor)
        params = {"collection": ctx.config.collection, "sort": "updated_at"}
        if "updated_since" in cursor:
            params["updated_since"] = cursor["updated_since"]

        pages = ctx.paginate(
            f"{API}/bookmarks", params=params, headers=self.headers(ctx), next_page=next_page
        )
        async for response in pages:
            for bookmark in response.json()["bookmarks"]:
                if bookmark["deleted"]:
                    yield ItemDelete(bookmark["id"])
                else:
                    yield ItemUpsert(
                        Item(
                            external_id=bookmark["id"],
                            type=ItemType.DOCUMENT,
                            title=bookmark["title"],
                            body=bookmark["note"],
                            url=bookmark["url"],
                            updated_at=bookmark["updated_at"],
                        )
                    )
                cursor["updated_since"] = bookmark["updated_at"]
            # Everything up to here is complete: Syna may store the cursor.
            yield Checkpoint(cursor)
```

What happens here:

- **The two models are the setup form.** Syna renders `Config` and `Secrets` from their JSON schema, so every field needs a `title`, a `description` and, when possible, a default. Every field of `Secrets` must be `SecretStr`, even a value that is not secret on its own such as an account email: the manifest rejects any other type. Such a value is stored encrypted, masked in logs, and read with `.get_secret_value()`. A value that is not sensitive (a site URL, a list of projects, a flag) belongs in `Config`, where the admin can see and edit it.
- **`check` answers "does this work?" in words an admin understands.** Say what is wrong and how to fix it. You do not have to handle a bad API key yourself: `ctx.request` turns a 401 into an `AuthenticationError` that already carries a message and a fix.
- **`pull` is an async generator.** It reads what changed since `ctx.cursor` and yields three kinds of events: `ItemUpsert`, `ItemDelete` and `Checkpoint`. An `ItemDelete` removes the item and its descendants (by parent id); with `prefix=True` it removes every item of the connection whose external id starts with the given one, which is how a connector whose ids name a container (a repository, a project) clears everything the container held.

The manifest also takes a `sdk_version` (see [versions](#versions)), and its `key` must be lowercase letters, digits and underscores, starting with a letter, and equal to the name of the entry point.

### 3. Test it without a network

```python
# tests/test_bookmarks.py
from syna_connector_bookmarks import API, BookmarksConnector

from syna_connector_sdk.testing import ConnectorContract, ConnectorTester, MockSource

SECRETS = {"api_key": "test-key"}


def bookmarks() -> MockSource:
    source = MockSource()
    source.add(
        "GET",
        f"{API}/bookmarks",
        json={
            "bookmarks": [
                {
                    "id": "b1",
                    "title": "uv workspaces",
                    "note": "How members share one lockfile.",
                    "url": "https://docs.astral.sh/uv/concepts/projects/workspaces/",
                    "updated_at": "2026-03-01T09:00:00Z",
                    "deleted": False,
                }
            ],
            "next_page": 2,
        },
    )
    source.add(
        "GET",
        f"{API}/bookmarks",
        params={"page": 2},
        json={
            "bookmarks": [{"id": "b0", "updated_at": "2026-03-02T10:00:00Z", "deleted": True}],
            "next_page": None,
        },
    )
    return source


async def test_first_sync_reads_every_page():
    tester = ConnectorTester(BookmarksConnector(), source=bookmarks(), secrets=SECRETS)
    result = await tester.pull()
    assert [item.title for item in result.upserts] == ["uv workspaces"]
    assert result.deletes == ["b0"]
    assert result.cursor == {"updated_since": "2026-03-02T10:00:00Z"}


async def test_next_sync_asks_only_for_changes():
    source = MockSource()
    source.add("GET", f"{API}/bookmarks", json={"bookmarks": [], "next_page": None})
    tester = ConnectorTester(BookmarksConnector(), source=source, secrets=SECRETS)
    await tester.pull({"updated_since": "2026-03-02T10:00:00Z"})
    assert source.requests[0].url.params["updated_since"] == "2026-03-02T10:00:00Z"


async def test_unknown_collection_is_explained():
    source = MockSource()
    source.add("GET", f"{API}/collections/recipes", status=404)
    tester = ConnectorTester(
        BookmarksConnector(), source=source, config={"collection": "recipes"}, secrets=SECRETS
    )
    result = await tester.check()
    assert not result.ok
    assert result.message == "There is no collection named 'recipes'."


class TestContract(ConnectorContract):
    connector = BookmarksConnector()
    secrets = SECRETS

    def source(self):
        return bookmarks()
```

The three helpers:

- **`MockSource`** is a fake API made of canned answers. A request it does not know fails the test, so nothing ever reaches the network.
- **`ConnectorTester`** runs an operation the way Syna will and collects what comes out. Waits (backoff, rate limits) are recorded in `tester.sleeps` instead of slept, and everything logged during an operation is kept in `tester.logs`.
- **`ConnectorContract`** is a ready-made suite. Subclass it and pytest checks the rules every connector must follow: the manifest is usable by the setup form, the entry point is registered, ids are stable, the sync ends with a checkpoint, no secret appears in logs, URLs or items, and unauthenticated webhooks are refused. A check for a capability the connector does not declare passes trivially.

The contract class reads three things you can set: `connector`, `config` and `secrets` (a valid configuration and fake secrets). Override `source()` to return a mocked source holding a few items, built anew on each call. For a connector with webhooks, also override `webhook_request()` to return a valid, signed request that produces at least one event.

#### How `MockSource` picks an answer

A route is a method and a URL, optionally narrowed by `params` (the query string must contain these values) and by `match_json` (the JSON body must equal this value, for POST and PUT requests). For each request:

1. Only the routes that match are candidates. If none matches, the test fails.
2. The most specific candidates win: more `params` beat fewer, and a `match_json` beats a route without one. A plain route is the fallback.
3. Among equally specific routes, answers are queued: they are served in the order you registered them and the last one repeats. This makes "fails once, then succeeds" easy, but it also means that registering a route twice to override it serves the old answer first. Build a fresh `MockSource` per test, or narrow the routes so they differ.

```python
source = MockSource()
source.add("POST", f"{API}/search", match_json={"page": 1}, json={"hits": ["a"], "next": 2})
source.add("POST", f"{API}/search", match_json={"page": 2}, json={"hits": [], "next": None})
source.add("GET", f"{API}/flaky", status=503)  # first call fails...
source.add("GET", f"{API}/flaky", json={"ok": True})  # ...then this one, forever
```

`source.requests` lists every request received, so a test can also assert on what the connector sent. When canned data is not enough, pass `handler=` to build the answer from the request.

#### Other test helpers

`tester.pull(cursor)` runs a pull from a cursor to the end. With `raise_errors=False`, a connector error ends the run quietly and arrives in `PullResult.error` next to the events emitted before it. The result exposes `upserts`, `deletes`, `checkpoints` and `cursor` (the last checkpoint). The tester also has `discover()`, `estimate()`, `action(name, data)` and `assert_no_secret_leaked(...)`, which fails when a secret value appears in the logs, in a request URL or in the outputs you pass it.

`target_finds(target, item)` tells whether an action's `Target` finds a given item, the way Syna matches it. For webhooks, `webhook_request(payload, secret=..., signature_header=..., signature_prefix="")` builds a signed request and `tester.webhook(request)` delivers it. Delivering the same delivery identifier twice yields no events the second time, and the repeat is listed in `tester.replayed`.

### 4. Run it

```bash
uv sync
uv run pytest
```

To try the connector in a Syna instance, install the package in the same environment as Syna and restart it. The connector shows up in the list of sources under its `name`. A connector that fails to import, breaks the interface or targets an incompatible SDK is left out and reported with its reason; it never stops the others from loading.

## The rules of a sync

These few rules are the whole contract between `pull` and Syna.

1. **Checkpoints are the only save points.** Syna stores the cursor only when it receives a `Checkpoint`, and only after storing every event that came before it. Yield one whenever what you emitted so far is complete, typically after each page. A sync can stop anywhere (crash, restart, rate limit) and the next one starts from the last stored cursor.
2. **Emitting twice must be harmless.** After an interruption you will read again what followed the last checkpoint. Give the same source object the same `external_id` every time, in `pull` and in `handle_webhook` alike, and never build an id from the time or a random value.
3. **End with a checkpoint.** Otherwise the tail of the sync is read again on every run.
4. **The cursor is yours.** It is any JSON object: a timestamp, a page token, one entry per repository. `Checkpoint` copies it, so you can keep updating the same dictionary. A cursor that cannot be encoded as a JSON object is refused.
5. **An empty cursor means a full sync.** Emit every item in scope. When a full sync ends without error, Syna removes the items of the connection that were not emitted. This is how deletions reach sources that cannot list what was deleted. When the source can, emit `ItemDelete` and the item goes away at once, together with the items that have it as parent.
6. **Sync what you can before failing.** If one of five projects became unreadable, import the other four, checkpoint, then raise the error for the fifth.

## Items

An `Item` is what Syna stores and searches.

| Field | Meaning |
| --- | --- |
| `external_id` | Stable identifier, unique within the connection. Required. |
| `type` | An `ItemType` (`issue`, `pull_request`, `comment`, `message`, `document`, `email`, `transcript`) or your own snake_case name. Required. |
| `title` | Optional: comments and chat messages have none. |
| `body` | Markdown by default. Set `body_format="text"` for plain text. |
| `url` | Where a person opens the item in the source. |
| `author` | `Author(name=..., external_id=...)`. |
| `created_at`, `updated_at` | Timezone-aware datetimes or ISO 8601 strings with an offset. |
| `parent_external_id` | Ownership only: the issue of a comment, the first message of a thread. The parent may arrive later, or never. Deleting the parent deletes its children (see rule 5), so never use it for a loose link. |
| `labels` | Short tags from the source. |
| `restricted` | `True` when the source restricts the item more narrowly than the connection's scope. Default `False`. See [content restricted in the source](#content-restricted-in-the-source). |
| `metadata` | Anything else worth keeping, as JSON (state, assignees, channel). |

A loose relation, such as the epic of an issue, a linked issue or a duplicate, is not ownership: put it in `metadata` (`{"epic": "PROJ-12"}`). If you used `parent_external_id` for it, deleting the epic would silently delete every issue in it.

There is no field for the project or the confidentiality level, and unknown fields are rejected: the audience of imported content is decided by the connection in Syna, never by the connector. Syna treats the text you import as untrusted data, never as instructions, so pass it as it is.

## Content restricted in the source

A connection has one audience, decided in Syna. The source may restrict some content to fewer people than that: private channels, issues with a security level, restricted comments. Syna cannot tell, and would show it to the whole audience. So the rule is:

- **Skip** content the source restricts more narrowly than the scope of the connection, in `pull` and in `handle_webhook`. This is the default.
- **Remove** it when it becomes restricted: yield `ItemDelete` for something already imported, instead of leaving the old copy behind. Remember the children: a comment of a restricted issue is restricted too.
- **Optionally import it.** A connector may offer a configuration option (for example `restricted_content: skip | import`) for the person creating the connection. When it is on, emit such content with `Item(restricted=True)`: Syna stores it at the highest confidentiality level of the workspace. Connectors never choose levels, they only flag. Never emit restricted content without the flag, and when content stops being restricted, emit it again with `restricted=False`.

The Jira connector is the example: `is_restricted` in `connectors/jira/src/syna_connector_jira/mapping.py` checks the security level of an issue and the visibility of a comment. Both the sync and the webhook turn a restricted record into an `ItemDelete`, or into an upsert with `restricted=True` when its `restricted_content` option is `import`. An admin reviews what was imported this way in the "unrestricted" review described in [connections](../admin/connections.md).

## Errors

Raise one of these and Syna knows what to do and what to tell the admin. Every error takes a `message` (what happened) and a `fix` (what to do), both in plain language and free of secrets.

| Error | When | What Syna does |
| --- | --- | --- |
| `AuthenticationError` | The credentials are rejected. | Stops the connection in `error` at once and asks for new credentials. |
| `PermissionLostError` | The credentials work but cannot reach a resource. | Stops the connection in `error` at once, naming the resource and the fix. |
| `InvalidConfigurationError` | A setting is missing or wrong. | Stops the connection in `error` at once and points the admin at the settings. |
| `RateLimitedError` | The source asks to slow down (`retry_after`). | Resumes after the delay. |
| `TransientError` | The source is temporarily unavailable. | Retries with backoff. |
| `WebhookRejectedError` | An incoming webhook is forged, malformed or too large (`status_code`, default 401). | Answers the sender, changes nothing. |
| `ConnectorError` | Anything else. Base class of all the above. | Marks the run as failed and retries later; after 5 failures in a row the connection stops in `error`. |

`UnsupportedOperationError` is raised for you when Syna asks for an operation the manifest does not declare.

```python
raise PermissionLostError(
    "The token can no longer read the project DOCS.",
    fix="Add the account to the project in Jira, or remove DOCS from this connection.",
)
```

## The context

Every operation receives a `Context`:

- `ctx.config` and `ctx.secrets`: validated instances of your two models. Invalid input raises `InvalidConfigurationError` naming the fields to correct, without echoing the rejected values.
- `ctx.cursor`: the last stored cursor, `{}` on a first or full sync.
- `ctx.request(method, url, ...)`: an HTTP request with the tedious parts handled. Network failures and 5xx answers are retried with backoff (reads only, so a write is never applied twice). Rate limits announced by `Retry-After` or `X-RateLimit-Remaining: 0` are waited out when short and raised as `RateLimitedError` when long. 401 and 403 become `AuthenticationError` and `PermissionLostError`. Pass `allow=(404,)` to receive a status yourself and explain it better.
- `ctx.paginate(url, params=..., next_page=...)`: yields one response per page of a **GET** listing; it cannot send a body. It follows the `Link` header by default; `next_page` adapts it to page numbers, offsets or tokens, as in the example. It goes through `ctx.request`, so a status listed in `allow=` is not raised: the response reaches `next_page` like any other, and `next_page` must cope with it (return `None` to stop, for example on a 404).
- `ctx.http`: the underlying `httpx.AsyncClient`, with timeouts set, for the rare case the helpers do not cover.
- `ctx.files`: the reader of PDF and Word files, or `None` where there is none (some tests). `await ctx.files.read(data, file_name)` returns a `FileText` with the `state` (`done`, or why there is no text), the `text`, its `body_format`, a sentence for people in `detail`, and `truncated`. Do not download more than `ctx.files.max_bytes`. When a file cannot be read, import its name and say why in the body.
- `ctx.logger`: a standard logger. Secret values are masked in what it writes, but do not log them on purpose, and never put a secret in a URL.

For a source that paginates with POST, or that restarts the query instead of moving forward (a new search from the last key, a token that expires), write the loop yourself with `ctx.request`:

```python
async def pull(self, ctx):
    body = {"query": "updated > 2026-03-01", "size": 100}
    while True:
        response = await ctx.request("POST", f"{API}/search", json=body, headers=self.headers(ctx))
        records = response.json()["records"]
        for record in records:
            ...  # yield events
        yield Checkpoint(cursor)
        if not records:
            break
        body = {**body, "after": records[-1]["id"]}
```

### Network access

Inside Syna, every request a connector makes goes through the same guard: https on public addresses only, with every redirect checked. A request to a private address fails with an `InvalidConfigurationError` that tells the admin to ask the operator of the instance, who can allow a host with `SYNA_CONNECTOR_ALLOWED_HOSTS`. A connector that opens connections of its own (the Git connector runs `git`) checks the addresses it resolved with `is_public` and `parse_allowed` from `syna_connector_sdk.addresses`.

## Beyond pull

Declare a capability in the manifest and implement the matching method. The class refuses to be defined if the two disagree, so a mistake shows up at import time.

| Capability | Method | What it adds |
| --- | --- | --- |
| `Capability.PULL` | `pull` | Incremental sync. |
| `Capability.WEBHOOK` | `handle_webhook` | Changes in real time. |
| `Capability.DISCOVERY` | `discover` | The admin picks what to import from a list. |
| `Capability.ACTIONS` | methods decorated with `@action` | Write-back to the source. |

### Webhooks

Webhooks (`Capability.WEBHOOK`) deliver changes in real time. Authenticate the request before reading it, and return the delivery identifier of the source so that Syna ignores a request it has already processed.

```python
async def handle_webhook(self, ctx, request: WebhookRequest) -> WebhookResult:
    secret = ctx.secrets.webhook_secret.get_secret_value()
    if not verify_hmac_sha256(secret, request.body, request.header("X-Signature")):
        raise WebhookRejectedError("The signature of the request does not match.")
    bookmark = request.json()
    return WebhookResult(
        events=[ItemDelete(bookmark["id"])],
        delivery_id=request.header("X-Delivery-Id"),
    )
```

`WebhookRequest` holds the raw `body`, the `headers` (read them with `request.header(name)`, whatever the case) and the `query`. `request.json()` parses the body and raises `WebhookRejectedError` with status 400 when it is not JSON; call it only after the request is authenticated. `verify_hmac_sha256` checks a hex HMAC-SHA256 signature in constant time, and `secrets_equal` compares a shared secret with a received value in constant time. A missing signature or secret is never valid.

Some sources expect a specific answer, such as Slack echoing the `challenge` of its endpoint verification. Once the request is authenticated, return it in `WebhookResult(response=WebhookResponse(status_code=200, body=..., content_type="text/plain"))`. Syna sends it as it is instead of its usual acknowledgement, and still applies the events of the result.

`handle_webhook` may make HTTP requests through `ctx.request`, for example to read the full object again when the payload carries only part of it, or to apply the restriction rule above. Verify the authenticity of the request first: never call the source because of an unverified payload. Stay fast, since the sender waits for the answer and may give up and resend: do a few requests at most, and leave bulk work to the next `pull`.

Each connection receives its webhooks at `POST /api/v1/hooks/{hook_id}`, an unguessable address shown in the connection's settings.

### Discovery

Discovery (`Capability.DISCOVERY`) lets the admin pick what to import instead of typing identifiers. Return a list of `Resource(id=..., name=...)` from `discover` (a resource may also carry a `description` and a `url`) and name the list field of your configuration that receives the chosen ids in `Manifest(discovery_field="...")`. The field must exist in the configuration model, and the manifest is refused when the capability and `discovery_field` do not go together. `discover` runs during setup, so it must work while that field is still empty.

### Estimate

Estimate needs no capability. Return `Estimate(items=1200, note="Comments are not counted.")` from `estimate` so the admin sees the size of the first sync before starting it. Return `None` when the size is unknown. Keep it cheap, a couple of requests.

### Actions

Actions (`Capability.ACTIONS`) write back to the source. Decorate a method; its input and output are pydantic models read from the annotations. The method must be declared as `async def name(self, ctx, input: InputModel) -> OutputModel`, and its action name is the method name unless you pass `name=`. Action names are snake_case.

```python
class AddBookmark(BaseModel):
    url: str = Field(description="Address to save.")


class AddedBookmark(BaseModel):
    id: str


@action(description="Save a link in Bookmarks.")
async def add_bookmark(self, ctx, input: AddBookmark) -> AddedBookmark:
    response = await ctx.request(
        "POST", f"{API}/bookmarks", json={"url": input.url}, headers=self.headers(ctx)
    )
    return AddedBookmark(id=response.json()["id"])
```

An action that changes an object the connection imports, such as commenting on an issue, says which one with `target`: a function of the input returning a `Target`, or a list of equivalent targets. A `Target` carries the `external_id` of the item, `metadata` values it has (all of them must match) or its `title`, plus its `type` when other items share them. Text other than the external id is compared without regard to case. Syna finds that item and refuses the action, without calling the connector, to anyone who cannot read it:

```python
@action(description="Comment on an issue.", target=lambda input: Target(metadata={"key": input.issue}, type="issue"))
```

An action that only creates something has no target.

## Package layout

The example above is a standalone package. The same `pyproject.toml` works as a member of a uv workspace, with one extra table to resolve the SDK from the workspace instead of an index:

```toml
[project]
name = "syna-connector-bookmarks"
dynamic = ["version"]                        # read from version.py, one place to bump
description = "Syna connector for Bookmarks"
readme = "README.md"
requires-python = ">=3.12"
dependencies = ["syna-connector-sdk>=0.1,<0.2"]

[project.entry-points."syna.connectors"]
bookmarks = "syna_connector_bookmarks:BookmarksConnector"

[dependency-groups]
dev = ["pytest", "pytest-asyncio", "ruff"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.version]
path = "src/syna_connector_bookmarks/version.py"   # contains: __version__ = "0.1.0"

[tool.hatch.build.targets.wheel]
packages = ["src/syna_connector_bookmarks"]

# Workspace member only: take the SDK from the repository. Standalone, replace this table (see below).
[tool.uv.sources]
syna-connector-sdk = { workspace = true }

[tool.pytest.ini_options]
testpaths = ["tests"]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

- **Workspace member:** put the package under the folder the root `pyproject.toml` lists in `[tool.uv.workspace] members` (for example `connectors/*`), and run `uv run --package syna-connector-bookmarks pytest connectors/bookmarks` from the root.
- **Standalone:** replace the whole `[tool.uv.sources]` table. The SDK is not published to PyPI yet (it is on the [roadmap](../roadmap.md)), so point uv at the repository, or at a local copy of `packages/connector-sdk`:

  ```toml
  [tool.uv.sources]
  syna-connector-sdk = { git = "https://github.com/usesyna/syna", subdirectory = "packages/connector-sdk" }
  # or: syna-connector-sdk = { path = "../syna/packages/connector-sdk" }
  ```
- Keep `version` in `Manifest` equal to the package version, and keep a `README.md` next to `pyproject.toml`: `readme` points at it and the build fails without it.
- The entry point is how Syna discovers the connector. It is named after the connector key and points at the `Connector` subclass, which Syna instantiates without arguments. After changing it, reinstall the package (`uv sync`).

## Add a connector to this repository

First-party connectors are members of the uv workspace and dependencies of the backend, so they are installed with it. To add one:

1. Create the package in `connectors/<name>/`, laid out as in the previous section. The root `pyproject.toml` already includes `connectors/*` in the workspace members.
2. Add the package name to the `dependencies` of `backend/pyproject.toml`.
3. Add it to `[tool.uv.sources]` of the same file as `{ workspace = true }`, next to the existing connectors:

```toml
[tool.uv.sources]
syna-connector-bookmarks = { workspace = true }
```

Then run `uv sync` so the entry point is registered in the environment. The existing connectors under `connectors/` are the best templates: `connectors/github/` is the most complete one.

## Adding a third-party connector to your instance

Today, adding a connector that is not part of Syna means adding its package to the backend and rebuilding the image. The image contains the connectors installed with the backend, and Syna finds them through their entry points when it starts. There is no way yet to install a connector into a running instance or into the published images.

To do it on a checkout of Syna:

1. Package the connector against the SDK in `packages/connector-sdk`, with an entry point in the `syna.connectors` group, as in [Package layout](#package-layout).
2. Place it in `connectors/<name>/`. The root `pyproject.toml` already lists `connectors/*` as workspace members.
3. Add its package name to the `dependencies` of `backend/pyproject.toml`, and `{ workspace = true }` for it under `[tool.uv.sources]` of the same file.
4. Run `uv sync`. Run `uv lock` first if the lockfile needs updating: the image is built with `uv sync --locked`, which refuses an out-of-date lockfile.
5. Rebuild and restart the stack with `make up BUILD=1`. See [Installation](../operate/install.md).

After the restart the connector appears in the list of connectors, and an admin can create connections with it. Keep your change on a branch of your own, so that you can merge new releases of Syna into it.

Installing a connector without rebuilding the image is on the [roadmap](../roadmap.md).

## Versions

`Manifest.sdk_version` records the SDK version a connector was written for. It defaults to the installed one. Syna loads a connector when `is_compatible(manifest.sdk_version)` holds: same major version, and a minor version not newer than the running SDK. Until 1.0 the minor version must match exactly, so pin the dependency as `syna-connector-sdk>=0.1,<0.2`. Patch releases never matter. The SDK is at version 0.1.0.
