"""The GitHub connector."""

import base64
import hashlib
import json
from bisect import bisect_left
from collections import Counter
from collections.abc import AsyncIterator
from typing import Any, NamedTuple
from urllib.parse import parse_qs, quote, urlsplit

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    ConnectorError,
    Context,
    Estimate,
    Event,
    InvalidConfigurationError,
    Item,
    ItemDelete,
    ItemEvent,
    ItemUpsert,
    Manifest,
    PermissionLostError,
    RateLimitedError,
    Resource,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResult,
    action,
    verify_hmac_sha256,
)

from .actions import AddCommentInput, AddedComment, CreatedIssue, CreateIssueInput, commented
from .config import GitHubConfig, GitHubSecrets
from .files import (
    PathFilter,
    describe_skipped,
    eligible_files,
    file_external_id,
    file_item,
    select_files,
)
from .mapping import (
    Repository,
    comment_item,
    files_scope,
    hides,
    is_pull_request_comment,
    issue_item,
    release_item,
    releases_scope,
    restricts,
    revoke,
)
from .version import __version__
from .webhook import is_imported, webhook_events

PER_PAGE = 100
#: Files read between two checkpoints of a full sync.
BATCH = 25
#: GitHub lists at most 300 files in a comparison of two commits, all on its first page:
#: further pages only carry more commits. A list this long may be cut short.
COMPARE_FILES = 300
NO_TOKEN_LIMIT = (
    "Without an access token only public repositories can be read, and GitHub allows just 60 "
    "requests per hour. Add an access token in the connection secrets to raise the limit "
    "and to read private repositories."
)

type GitHubContext = Context[GitHubConfig, GitHubSecrets]


class Head(NamedTuple):
    """The branch files are read from and the commit it points to."""

    branch: str
    commit: str
    #: True when the branch chosen in the settings does not exist in the repository.
    fell_back: bool


class GitHubConnector(Connector[GitHubConfig, GitHubSecrets]):
    manifest = Manifest(
        key="github",
        name="GitHub",
        description=(
            "Imports issues, pull requests, comments, documentation, releases and optionally "
            "source files from GitHub repositories."
        ),
        version=__version__,
        config_model=GitHubConfig,
        secrets_model=GitHubSecrets,
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
        discovery_field="repositories",
    )

    async def check(self, ctx: GitHubContext) -> CheckResult:
        config = ctx.config
        notes = []
        if ctx.secrets.access_token is None:
            who = "Connected without an access token."
            notes.append(NO_TOKEN_LIMIT)
        else:
            # Installation tokens cannot call /user; the repositories below still prove they work.
            user = await self._request(ctx, "GET", "/user", allow=(403,))
            who = (
                f"Connected as {user.json()['login']}." if user.status_code == 200 else "Connected."
            )
        if config.code and not config.code_paths:
            notes.append("Source code is on but no paths are chosen, so none is imported.")
        names = config.repositories
        if not names:
            return CheckResult.success(
                " ".join([f"{who} Choose the repositories to import.", *notes])
            )
        for name in names:
            repository = Repository.from_api((await self._read(ctx, name)).json())
            try:
                await self._read(ctx, name, "/issues", per_page=1)
            except PermissionLostError:
                return CheckResult.failure(
                    f"The token can see the repository {name} but cannot read its issues.",
                    fix="Grant the token read access to Issues and Pull requests on GitHub.",
                )
            if hides(config, repository):
                notes.append(f"{name} is private, so it is not imported.")
            elif config.imports_files:
                try:
                    head = await self._head(ctx, repository)
                except PermissionLostError as error:
                    return CheckResult.from_error(error)
                if head and head.fell_back:
                    notes.append(_fallback(repository, config, head))
        count = "1 repository" if len(names) == 1 else f"{len(names)} repositories"
        return CheckResult.success(" ".join([f"{who} {count} can be read.", *notes]))

    async def discover(self, ctx: GitHubContext) -> list[Resource]:
        if ctx.secrets.access_token is None:
            # Nothing can be listed without a token: describe the repositories typed in.
            found = [(await self._read(ctx, name)).json() for name in ctx.config.repositories]
        else:
            pages = ctx.paginate(
                f"{ctx.config.api_url}/user/repos",
                params={"per_page": PER_PAGE, "sort": "full_name"},
                headers=_headers(ctx),
            )
            found = [data async for response in pages for data in response.json()]
        return [await self._resource(ctx, data) for data in found]

    async def estimate(self, ctx: GitHubContext) -> Estimate:
        config = ctx.config
        since = _start(config)
        total = 0
        notes: list[str] = []
        for name in config.repositories:
            repository = None
            if (
                config.imports_files
                or config.releases
                or config.private_repositories != "connection_level"
            ):
                repository = Repository.from_api((await self._read(ctx, name)).json())
                if hides(config, repository):
                    notes.append(f"{name} is private, so it is not imported.")
                    continue
            for kind, wanted in (("issue", config.issues), ("pr", config.pull_requests)):
                if not wanted:
                    continue
                query = f"repo:{name} is:{kind}"
                if config.start_date:
                    query += f" updated:>={config.start_date.isoformat()}"
                found = await self._request(
                    ctx, "GET", "/search/issues", params={"q": query, "per_page": 1}, allow=(422,)
                )
                if found.status_code == 422:
                    raise _unreadable(name)
                total += found.json()["total_count"]
            if config.comments:
                params = {"since": since} if since else {}
                total += _count(
                    await self._read(ctx, name, "/issues/comments", per_page=1, **params)
                )
            if repository and config.releases:
                total += _count(await self._read(ctx, name, "/releases", per_page=1))
            if repository and config.imports_files:
                count, found = await self._estimate_files(ctx, repository)
                total += count
                notes += found
        if config.comments and not (config.issues and config.pull_requests):
            notes.insert(0, "Comments are counted for issues and pull requests together.")
        if config.code and not config.code_paths:
            notes.append("Source code is on but no paths are chosen, so none is imported.")
        return Estimate(items=total, note=" ".join(notes) or None)

    async def _estimate_files(
        self, ctx: GitHubContext, repository: Repository
    ) -> tuple[int, list[str]]:
        """Files that match in a repository, and what to tell the admin about them."""
        config = ctx.config
        head = await self._head(ctx, repository)
        if head is None:
            return 0, [f"{repository.full_name} is empty."]
        notes = [_fallback(repository, config, head)] if head.fell_back else []
        chosen, skipped = select_files(await self._blobs(ctx, repository, head.commit), config)
        notes += [f"{repository.full_name}: {text}" for text in describe_skipped(skipped, config)]
        return len(chosen), notes

    async def pull(self, ctx: GitHubContext) -> AsyncIterator[Event]:
        cursor: dict[str, Any] = {"repositories": dict(ctx.cursor.get("repositories", {}))}
        async for event in self._forget_removed(ctx, cursor):
            yield event
        unreadable: list[PermissionLostError] = []
        for name in ctx.config.repositories:
            try:
                async for event in self._pull_repository(ctx, name, cursor):
                    yield event
            except PermissionLostError as error:
                # The other repositories are still synchronized; the error is raised last.
                unreadable.append(error)
        if unreadable:
            raise unreadable[0]

    async def handle_webhook(self, ctx: GitHubContext, request: WebhookRequest) -> WebhookResult:
        secret = ctx.secrets.webhook_secret
        if secret is None:
            raise WebhookRejectedError(
                "This connection has no webhook secret, so incoming events cannot be trusted.",
                fix="Save in the connection the secret entered in the webhook settings on GitHub.",
            )
        signature = request.header("X-Hub-Signature-256") or ""
        if not signature.startswith("sha256=") or not verify_hmac_sha256(
            secret.get_secret_value(), request.body, signature.removeprefix("sha256=")
        ):
            raise WebhookRejectedError(
                "The signature of the request does not match the webhook secret.",
                fix="Check that the webhook on GitHub uses the secret saved in the connection.",
            )
        delivery = request.header("X-GitHub-Delivery")
        if not delivery:
            raise WebhookRejectedError(
                "The request has no X-GitHub-Delivery header.", status_code=400
            )
        # The signature covers the body alone, so the delivery header could be changed to
        # replay a body signed long ago: the signed content is a replay key of its own.
        replay_key = f"sha256:{hashlib.sha256(request.body).hexdigest()}"
        if await request.already_received(delivery, replay_key):
            # Nothing to ask GitHub for a replay: the engine drops it.
            return WebhookResult(delivery_id=delivery, replay_key=replay_key)
        try:
            event, payload = request.header("X-GitHub-Event"), request.json()
            if event == "push":
                events = await self._push_events(ctx, payload)
            else:
                events = webhook_events(ctx.config, event, payload)
        except (KeyError, TypeError, ValueError) as exc:
            raise WebhookRejectedError(
                "The request does not look like a GitHub event.", status_code=400
            ) from exc
        return WebhookResult(events=events, delivery_id=delivery, replay_key=replay_key)

    @action(description="Create an issue in one of the repositories of the connection.")
    async def create_issue(self, ctx: GitHubContext, input: CreateIssueInput) -> CreatedIssue:
        created = await self._write(
            ctx,
            input.repository,
            "/issues",
            {"title": input.title, "body": input.body, "labels": input.labels},
            refused=f"The token cannot create issues in the repository {input.repository}.",
        )
        return CreatedIssue(number=created["number"], url=created["html_url"])

    @action(description="Add a comment to an issue or a pull request.", target=commented)
    async def add_comment(self, ctx: GitHubContext, input: AddCommentInput) -> AddedComment:
        created = await self._write(
            ctx,
            input.repository,
            f"/issues/{input.number}/comments",
            {"body": input.body},
            refused=(
                f"There is no issue or pull request #{input.number} in the repository "
                f"{input.repository}, or the token cannot comment on it."
            ),
        )
        return AddedComment(id=created["id"], url=created["html_url"])

    async def _write(
        self, ctx: GitHubContext, repository: str, path: str, body: dict[str, Any], *, refused: str
    ) -> dict[str, Any]:
        """POST to a repository of the connection and return the created object."""
        if repository.lower() not in {name.lower() for name in ctx.config.repositories}:
            raise InvalidConfigurationError(
                f"The repository {repository} is not part of this connection.",
                fix="Add it to the repositories of the connection first.",
            )
        response = await self._request(
            ctx, "POST", f"/repos/{repository}{path}", json=body, allow=(403, 404, 410, 422)
        )
        if response.status_code in (403, 404):
            raise PermissionLostError(
                refused, fix="Grant the token write access to Issues on GitHub."
            )
        if response.status_code == 410:
            raise ConnectorError(
                f"Issues are turned off in the repository {repository}.",
                fix="Turn issues on in the settings of the repository on GitHub.",
            )
        if response.status_code == 422:
            raise ConnectorError(
                f"GitHub did not accept the request: {response.json().get('message', 'invalid')}.",
                fix="Check that the labels exist and that the conversation is not locked.",
            )
        return response.json()

    async def _pull_repository(
        self, ctx: GitHubContext, name: str, cursor: dict[str, Any]
    ) -> AsyncIterator[Event]:
        config = ctx.config
        try:
            found = await self._read(ctx, name)
        except PermissionLostError:
            async for event in self._revoke_unreadable(name, cursor):
                yield event
            raise
        repository = Repository.from_api(found.json())
        state = dict(cursor["repositories"].get(name.lower(), {}))
        cursor["repositories"][name.lower()] = state
        # The name returned by GitHub is the current one, even after a rename.
        name = repository.full_name

        if hides(config, repository):
            async for event in self._forget(ctx, repository, state, cursor):
                yield event
            return
        if "skipped" in state or "forgetting" in state or "revoked" in state:
            # The repository was left out while it was private or unreadable, and is
            # importable again.
            state.clear()
        restricted = restricts(config, repository)
        if bool(state.get("restricted")) != restricted:
            if restricted and state:
                # Stored openly until now: removed first, then imported again as restricted.
                for event in revoke(repository.id):
                    yield event
            # What was imported must be stored again with the new confidentiality.
            state.pop("issues", None)
            state.pop("comments", None)
            if "files" in state:
                state["files"] = {k: v for k, v in state["files"].items() if k in ("sig", "name")}
            if restricted:
                state["restricted"] = True
            else:
                state.pop("restricted")

        state["id"] = repository.id
        if config.issues or config.pull_requests:
            if not state.get("scoped"):
                # Issues stored before they had the repository as parent get it, once.
                state.pop("issues", None)
                state["scoped"] = True
            # This listing returns issues and pull requests alike.
            start = state.get("issues") or _start(config)
            async for records, since in self._changed(ctx, name, "/issues", start, state="all"):
                for record in records:
                    pull_request = "pull_request" in record
                    if config.pull_requests if pull_request else config.issues:
                        yield ItemUpsert(
                            issue_item(
                                repository, record, pull_request=pull_request, restricted=restricted
                            )
                        )
                if since:
                    state["issues"] = since
                yield Checkpoint(cursor)

        if config.comments:
            start = state.get("comments") or _start(config)
            async for records, since in self._changed(ctx, name, "/issues/comments", start):
                for record in records:
                    on_pull_request = is_pull_request_comment(record)
                    if config.pull_requests if on_pull_request else config.issues:
                        yield ItemUpsert(comment_item(repository, record, restricted=restricted))
                if since:
                    state["comments"] = since
                yield Checkpoint(cursor)

        async for event in self._pull_files(ctx, repository, state, cursor, restricted):
            yield event
        async for event in self._pull_releases(ctx, repository, state, cursor, restricted):
            yield event

    async def _resource(self, ctx: GitHubContext, data: dict[str, Any]) -> Resource:
        repository = Repository.from_api(data)
        visibility = data.get("visibility") or ("private" if repository.private else "public")
        text = [f"{visibility.capitalize()}, default branch {repository.default_branch}."]
        config = ctx.config
        if config.branch and config.imports_files and is_imported(config, repository):
            head = await self._head(ctx, repository)
            if head and head.fell_back:
                text.append(_fallback(repository, config, head))
        if data.get("description"):
            text.append(data["description"])
        return Resource(
            id=repository.full_name,
            name=repository.full_name,
            description=" ".join(text),
            url=repository.html_url,
        )

    async def _forget_removed(
        self, ctx: GitHubContext, cursor: dict[str, Any]
    ) -> AsyncIterator[Event]:
        """Remove the files and releases of the repositories no longer in the settings."""
        configured = {name.lower() for name in ctx.config.repositories}
        gone = [key for key in cursor["repositories"] if key not in configured]
        for key in gone:
            state = cursor["repositories"].pop(key)
            if "id" in state:
                yield ItemDelete(files_scope(state["id"]))
                yield ItemDelete(releases_scope(state["id"]))
        if gone:
            yield Checkpoint(cursor)

    async def _forget(
        self,
        ctx: GitHubContext,
        repository: Repository,
        state: dict[str, Any],
        cursor: dict[str, Any],
    ) -> AsyncIterator[Event]:
        """Remove what a repository left in the memory, because it is private and not wanted."""
        if "skipped" in state:
            return
        if state:
            # Everything goes at once, without reading GitHub, also what an earlier
            # version stored without the repository as parent (see ``revoke``).
            for event in revoke(repository.id):
                yield event
        state.clear()
        state["skipped"] = True
        yield Checkpoint(cursor)

    async def _revoke_unreadable(self, name: str, cursor: dict[str, Any]) -> AsyncIterator[Event]:
        """Remove what a repository left when it can no longer be read: it may be private now.

        Nothing is asked from GitHub. The next sync that can read it imports it again.
        """
        known = cursor["repositories"].get(name.lower(), {})
        if "id" not in known:
            return
        for event in revoke(known["id"]):
            yield event
        state = {"id": known["id"], "revoked": True}
        if known.get("scoped"):
            state["scoped"] = True
        cursor["repositories"][name.lower()] = state
        yield Checkpoint(cursor)

    async def _pull_releases(
        self,
        ctx: GitHubContext,
        repository: Repository,
        state: dict[str, Any],
        cursor: dict[str, Any],
        restricted: bool,
    ) -> AsyncIterator[Event]:
        """Emit the published releases again at every sync: they are few, and editing one on
        GitHub does not move any date to resume from."""
        if not ctx.config.releases:
            if state.pop("releases", None):
                yield ItemDelete(releases_scope(repository.id))
                yield Checkpoint(cursor)
            return
        state["id"] = repository.id
        page = 1
        while True:
            query = {"per_page": PER_PAGE, **({"page": page} if page > 1 else {})}
            records = (await self._read(ctx, repository.full_name, "/releases", **query)).json()
            for record in records:
                if not record.get("draft"):
                    yield ItemUpsert(release_item(repository, record, restricted=restricted))
            if len(records) < PER_PAGE:
                break
            page += 1
        state["releases"] = True
        yield Checkpoint(cursor)

    async def _pull_files(
        self,
        ctx: GitHubContext,
        repository: Repository,
        state: dict[str, Any],
        cursor: dict[str, Any],
        restricted: bool,
    ) -> AsyncIterator[Event]:
        """Keep the files of the repository up to date.

        ``state["files"]`` holds ``sig`` (what is imported: branch and patterns), ``name`` of
        the repository, ``head`` (the commit last synchronized) and, during a full read,
        ``target`` (the commit being read) and ``after`` (the last path done). While the
        changes since ``head`` are read, ``step`` holds the ``commit`` they lead to and the
        paths ``done``.

        When the branch or the patterns change, the parent of all the files is deleted and
        everything is read again. The same happens when the history cannot be compared with
        the last commit. It is simpler than remembering every file, and as correct.
        """
        config = ctx.config
        scope = files_scope(repository.id)
        files = state.get("files")
        if not config.imports_files:
            if files:
                yield ItemDelete(scope)
                del state["files"]
                yield Checkpoint(cursor)
            return
        head = await self._head(ctx, repository)
        if head is None:
            ctx.logger.info("%s is empty: no files to import.", repository.full_name)
            return
        state["id"] = repository.id
        signature = _signature(config, head.branch)
        if files and files.get("sig") != signature:
            yield ItemDelete(scope)
            files = None
        if files is None or files.get("name") != repository.full_name:
            # A renamed repository changes the address of every file: read them all again.
            files = {"sig": signature, "name": repository.full_name}
        state["files"] = files

        if files.get("head"):
            while files["head"] != head.commit:
                # A comparison cut short is finished first, up to the commit it was reading.
                step = files.setdefault("step", {"commit": head.commit, "done": []})
                changes = await self._compare(ctx, repository, files["head"], step["commit"])
                if changes is None:
                    break
                skipped: Counter[str] = Counter()
                saved = len(step["done"])
                async for event in self._file_events(
                    ctx,
                    repository,
                    head.branch,
                    step["commit"],
                    changes,
                    restricted,
                    skipped,
                    step["done"],
                ):
                    yield event
                    if len(step["done"]) - saved >= BATCH:
                        saved = len(step["done"])
                        yield Checkpoint(cursor)
                files["head"] = files.pop("step")["commit"]
                _report(ctx, repository, skipped)
                yield Checkpoint(cursor)
            else:
                yield Checkpoint(cursor)
                return
            yield ItemDelete(scope)
            files = state["files"] = {"sig": signature, "name": repository.full_name}
            yield Checkpoint(cursor)

        files.setdefault("target", head.commit)
        async for event in self._read_files(
            ctx, repository, head.branch, files, cursor, restricted
        ):
            yield event
        yield Checkpoint(cursor)

    async def _read_files(
        self,
        ctx: GitHubContext,
        repository: Repository,
        branch: str,
        files: dict[str, Any],
        cursor: dict[str, Any],
        restricted: bool,
    ) -> AsyncIterator[Event]:
        """Read the whole commit in ``files["target"]``, with a checkpoint every few files."""
        config = ctx.config
        filter_ = PathFilter(config)
        chosen, skipped = select_files(await self._blobs(ctx, repository, files["target"]), config)
        done = files.get("after")
        pending = [entry for entry in chosen if done is None or entry["path"] > done]
        for number, entry in enumerate(pending, 1):
            item = await self._file_item(
                ctx,
                repository,
                branch,
                entry["path"],
                entry["sha"],
                filter_.classify(entry["path"]),
                restricted,
                skipped,
            )
            if item:
                yield ItemUpsert(item)
            if number % BATCH == 0 and number < len(pending):
                files["after"] = entry["path"]
                yield Checkpoint(cursor)
        files["head"] = files.pop("target")
        files.pop("after", None)
        _report(ctx, repository, skipped)

    async def _file_events(
        self,
        ctx: GitHubContext,
        repository: Repository,
        branch: str,
        commit: str,
        changes: list[dict[str, Any]],
        restricted: bool,
        skipped: Counter[str],
        done: list[str] | None = None,
    ) -> AsyncIterator[ItemEvent]:
        """Events for the files of a comparison: added, modified, removed and renamed.

        What is imported is decided as in a full read: the tree of ``commit`` is listed and the
        first files in path order are kept, up to the cap. A changed file is imported when it
        is kept and deleted otherwise. An unchanged file is touched only when the changes may
        have moved it across the cap: files added before it push it out, files removed before
        it let it in. Only the files to import are downloaded. Those in ``done`` were by an
        earlier sync, and each one downloaded now is added to it.
        """
        done = [] if done is None else done
        before = set(done)
        config = ctx.config
        filter_ = PathFilter(config)
        found, _ = eligible_files(await self._blobs(ctx, repository, commit), config)
        cap = config.max_files_per_repository
        kept = {entry["path"]: entry for entry in found[:cap]}
        added, removed = set(), set()
        for change in changes:
            if change["status"] != "removed":
                added.add(change["filename"])
            if change["status"] == "renamed":
                removed.add(change["previous_filename"])
            elif change["status"] not in ("added", "copied"):
                removed.add(change["filename"])

        for change in changes:
            path = change["filename"]
            if change["status"] == "renamed" and filter_.classify(change["previous_filename"]):
                yield ItemDelete(file_external_id(repository, change["previous_filename"]))
            kind = filter_.classify(path)
            if not kind or path in before:
                continue
            item = None
            if change["status"] != "removed" and path in kept:
                item = await self._file_item(
                    ctx, repository, branch, path, kept[path]["sha"], kind, restricted, skipped
                )
                done.append(path)
            if item:
                yield ItemUpsert(item)
            else:
                # Removed, beyond the cap, or no longer readable (too large, turned binary).
                yield ItemDelete(file_external_id(repository, path))

        removed_before = sorted(path for path in removed if filter_.classify(path))
        changed = 0
        for rank, entry in enumerate(found):
            path = entry["path"]
            if path in added:
                changed += 1
                continue
            # Unchanged files before this one, the same before and after the changes. Its
            # rank before was that, plus at most the changed files that came before it then.
            unchanged = rank - changed
            if unchanged >= cap:
                break
            kind = filter_.classify(path)
            if rank >= cap:
                yield ItemDelete(file_external_id(repository, path))
            elif (
                kind and path not in before and unchanged + bisect_left(removed_before, path) >= cap
            ):
                item = await self._file_item(
                    ctx, repository, branch, path, entry["sha"], kind, restricted, skipped
                )
                done.append(path)
                yield ItemUpsert(item) if item else ItemDelete(file_external_id(repository, path))

    async def _file_item(
        self,
        ctx: GitHubContext,
        repository: Repository,
        branch: str,
        path: str,
        sha: str,
        kind: str,
        restricted: bool,
        skipped: Counter[str],
    ) -> Item | None:
        """Read a file and build its item. None, and a count in ``skipped``, when it is left out."""
        config = ctx.config
        blob = (await self._read(ctx, repository.full_name, f"/git/blobs/{sha}")).json()
        if blob["size"] > config.max_file_size_kb * 1024:
            skipped["too_large"] += 1
            return None
        if blob.get("encoding") == "base64":
            content = base64.b64decode(blob["content"])
        else:
            content = blob["content"].encode()
        item = file_item(repository, branch, path, sha, content, kind, restricted=restricted)
        if item is None:
            skipped["binary"] += 1
        return item

    async def _head(self, ctx: GitHubContext, repository: Repository) -> Head | None:
        """The branch to read and its latest commit. None when the repository is empty."""
        wanted = ctx.config.branch
        # An empty name is skipped, and a branch that is also the default one is tried once.
        for branch in dict.fromkeys(name for name in (wanted, repository.default_branch) if name):
            response = await self._request(
                ctx,
                "GET",
                f"/repos/{repository.full_name}/branches/{quote(branch, safe='/')}",
                allow=(403, 404),
            )
            if response.status_code == 200:
                return Head(
                    branch,
                    response.json()["commit"]["sha"],
                    fell_back=branch != wanted and bool(wanted),
                )
            if response.status_code == 403:
                raise PermissionLostError(
                    f"The token can see the repository {repository.full_name} but cannot read "
                    "its files.",
                    fix=(
                        "Grant the token read access to Contents on GitHub, or turn off "
                        "documentation and source code in the connection."
                    ),
                )
        return None

    async def _blobs(
        self, ctx: GitHubContext, repository: Repository, commit: str
    ) -> list[dict[str, Any]]:
        """Every file of a commit. A tree too large for one answer is read folder by folder."""
        name = repository.full_name
        tree = (await self._read(ctx, name, f"/git/trees/{commit}", recursive=1)).json()
        if not tree.get("truncated"):
            return [entry for entry in tree["tree"] if entry["type"] == "blob"]
        return await self._walk(ctx, name, tree["sha"], "", PathFilter(ctx.config))

    async def _walk(
        self, ctx: GitHubContext, name: str, tree_sha: str, prefix: str, filter_: PathFilter
    ) -> list[dict[str, Any]]:
        blobs = []
        for entry in (await self._read(ctx, name, f"/git/trees/{tree_sha}")).json()["tree"]:
            path = prefix + entry["path"]
            if entry["type"] == "blob":
                blobs.append({**entry, "path": path})
            elif entry["type"] == "tree" and not filter_.prunes(path):
                blobs += await self._walk(ctx, name, entry["sha"], f"{path}/", filter_)
        return blobs

    async def _compare(
        self, ctx: GitHubContext, repository: Repository, base: str, head: str
    ) -> list[dict[str, Any]] | None:
        """Files changed between two commits, or None when they cannot be compared.

        That is the case when the base commit is gone, when the history was rewritten so that
        ``head`` does not descend from it, and when more files changed than GitHub lists.
        """
        response = await self._request(
            ctx,
            "GET",
            f"/repos/{repository.full_name}/compare/{base}...{head}",
            allow=(404, 422),
        )
        if response.status_code != 200:
            return None
        comparison = response.json()
        if comparison["status"] not in ("ahead", "identical"):
            return None
        changes = comparison.get("files", [])
        if len(changes) >= COMPARE_FILES:
            return None
        return changes

    async def _push_events(self, ctx: GitHubContext, payload: dict[str, Any]) -> list[ItemEvent]:
        """Files changed by a push to the branch in use. The next sync fixes whatever is missed."""
        config = ctx.config
        repository = Repository.from_api(payload["repository"])
        if not (config.imports_files and is_imported(config, repository)) or hides(
            config, repository
        ):
            return []
        branch = config.branch or repository.default_branch
        if payload["ref"] != f"refs/heads/{branch}" or payload.get("deleted"):
            return []
        before = payload["before"]
        if set(before) == {"0"}:  # the branch was just created
            return []
        try:
            changes = await self._compare(ctx, repository, before, payload["after"])
            if changes is None:
                return []
            return [
                event
                async for event in self._file_events(
                    ctx,
                    repository,
                    branch,
                    payload["after"],
                    changes,
                    restricts(config, repository),
                    Counter(),
                )
            ]
        except ConnectorError as error:
            ctx.logger.warning(
                "A push to %s was not applied: %s", repository.full_name, error.message
            )
            return []

    async def _changed(
        self, ctx: GitHubContext, repository: str, path: str, since: str | None, **params: Any
    ) -> AsyncIterator[tuple[list[dict[str, Any]], str | None]]:
        """Yield pages of records updated at or after ``since``, oldest first.

        Each page comes with the timestamp to resume from. Instead of walking page numbers,
        which skip records when one of them is updated in the meantime and moves to the end
        of the list, every request restarts from the last timestamp seen. Records sharing
        that timestamp come back once more and are filtered out.
        """
        page = 1
        seen_at_since: set[int] = set()
        while True:
            query = {**params, "sort": "updated", "direction": "asc", "per_page": PER_PAGE}
            if since:
                query["since"] = since
            if page > 1:
                query["page"] = page
            records = (await self._read(ctx, repository, path, **query)).json()
            fresh = [record for record in records if record["id"] not in seen_at_since]
            if records:
                last = records[-1]["updated_at"]
                if last != since:
                    since, page, seen_at_since = last, 1, set()
                else:
                    # A full page of records updated in the same second: keep paging.
                    page += 1
                seen_at_since.update(r["id"] for r in records if r["updated_at"] == since)
            yield fresh, since
            if len(records) < PER_PAGE:
                return

    async def _read(
        self, ctx: GitHubContext, repository: str, path: str = "", **params: Any
    ) -> httpx.Response:
        """GET something of a repository. Any refusal means the token cannot read it."""
        response = await self._request(
            ctx, "GET", f"/repos/{repository}{path}", params=params, allow=(403, 404)
        )
        if response.status_code != 200:
            raise _unreadable(repository, public_only=ctx.secrets.access_token is None)
        return response

    async def _request(
        self, ctx: GitHubContext, method: str, path: str, **kwargs: Any
    ) -> httpx.Response:
        try:
            return await ctx.request(
                method, f"{ctx.config.api_url}{path}", headers=_headers(ctx), **kwargs
            )
        except AuthenticationError:
            raise AuthenticationError(
                "GitHub rejected the access token: it is wrong, expired or revoked.",
                fix="Create a new token on GitHub and save it in the connection secrets.",
            ) from None
        except RateLimitedError as error:
            if ctx.secrets.access_token is not None:
                raise
            raise RateLimitedError(
                "GitHub is limiting the requests made without an access token.",
                fix=f"{NO_TOKEN_LIMIT} Meanwhile the sync resumes on its own.",
                retry_after=error.retry_after,
            ) from None


def _headers(ctx: GitHubContext) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if ctx.secrets.access_token is not None:
        headers["Authorization"] = f"Bearer {ctx.secrets.access_token.get_secret_value()}"
    return headers


def _signature(config: GitHubConfig, branch: str) -> str:
    """What decides which files are imported. A change of it makes the old files stale."""
    chosen = [
        branch,
        config.documentation,
        config.code_paths if config.code else [],
        config.exclude_paths,
        config.max_file_size_kb,
        config.max_files_per_repository,
    ]
    return hashlib.sha256(json.dumps(chosen).encode()).hexdigest()[:16]


def _fallback(repository: Repository, config: GitHubConfig, head: Head) -> str:
    return (
        f"{repository.full_name} has no branch named {config.branch}: "
        f"files are read from its default branch, {head.branch}."
    )


def _report(ctx: GitHubContext, repository: Repository, skipped: Counter[str]) -> None:
    for sentence in describe_skipped(skipped, ctx.config):
        ctx.logger.info("%s: %s", repository.full_name, sentence)


def _start(config: GitHubConfig) -> str | None:
    return f"{config.start_date.isoformat()}T00:00:00Z" if config.start_date else None


def _unreadable(name: str, *, public_only: bool = False) -> PermissionLostError:
    if public_only:
        return PermissionLostError(
            f"The repository {name} is not public, or it does not exist.",
            fix="Check the name, or add an access token in the connection secrets.",
        )
    return PermissionLostError(
        f"The token cannot read the repository {name}.",
        fix=(
            "Check that the repository still exists under this name and that the token has "
            "access to it, or remove it from the connection."
        ),
    )


def _count(listing: httpx.Response) -> int:
    """Size of a listing requested one record per page: the number of its last page."""
    last = listing.links.get("last", {}).get("url")
    if last is None:
        return len(listing.json())
    return int(parse_qs(urlsplit(last).query)["page"][0])
