"""The Git repository connector.

How a sync works
================

1. ``git ls-remote`` gives the commit at the head of the branch (the default branch when none
   is set). When the cursor says that commit was already synced with the same settings, the
   run only fetches it again if the webhook baseline needs rebuilding.
2. Otherwise the head commit is fetched, shallow and alone, into a bare repository kept in the
   cache folder, and ``git ls-tree`` lists every file with its blob id and size. The patterns
   and limits of the connection select the files to import.
3. The cursor holds, for every file imported, its key (a hash of the repository address and
   the path, which is also its item identifier) and the start of its blob id. Comparing the
   selection with it gives exactly what to do, whatever happened in between (new commits,
   force-pushes, a lost cache): files whose blob changed or that are new are emitted, files
   that left the selection (deleted, renamed, excluded, grown too large) are deleted.
4. The cursor also holds a fingerprint of the settings (address, branch, patterns, limits,
   link, visibility). When it changes, every file that remains is emitted again and the rest
   is deleted explicitly, so a new branch or new patterns leave nothing stale.
5. Deletions come first, then files are read with ``git cat-file --batch`` in batches, each
   followed by a checkpoint carrying the updated listing, so an interrupted run resumes with
   what is left. The commit is recorded only when the run completes.

An empty cursor is a full sync: every selected file is emitted and the engine removes what
was not. Binary files and Git LFS pointers are recognized when read; they are remembered in
the cursor (blob id prefixed with '-') so they are not read again, and an item imported
earlier from such a path is deleted.

The cache is only an optimisation: a missing or corrupt cache is fetched again. The cursor is
the source of truth.

Webhooks
========

A completed sync records its commit and settings fingerprint in the cache for webhooks.
An authenticated push to the branch of the connection is answered by fetching the
new head and comparing it with that commit, within a few seconds and a bounded number of
files: the events describe the current state of the branch and the next sync confirms them.
When the cache has no such record, the work does not fit the bounds, or the host is slow, the
request is acknowledged without events and the next scheduled sync imports the push.
"""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Mapping

from syna_connector_sdk import (
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    ConnectorError,
    Context,
    Estimate,
    Event,
    InvalidConfigurationError,
    ItemDelete,
    ItemEvent,
    ItemUpsert,
    Manifest,
    Resource,
    TransientError,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResult,
)

from .config import GitConfig, GitSecrets, is_branch_name
from .files import (
    RepoFile,
    TreeEntry,
    describe_skipped,
    external_id,
    file_item,
    select_files,
    unreadable_reason,
    web_template,
)
from .git import (
    FETCH_TIMEOUT,
    SYNCED_REF,
    CacheProblem,
    Credentials,
    DownloadTooLarge,
    Git,
    RemoteRefs,
    RepositoryCache,
)
from .remote import RemoteUrl, parse_url, pin, resolve
from .ssh import HostKeyError, SshTransport
from .version import __version__
from .webhook import authentic, delivery_id, is_ping, pushed_branches

CURSOR_VERSION = 1
BATCH_SIZE = 50
BLOB_PREFIX = 12
LOCK_TIMEOUT = 600.0
#: A webhook is answered within this many seconds, or left to the next sync.
WEBHOOK_BUDGET = 8.0
WEBHOOK_LOCK_TIMEOUT = 2.0
WEBHOOK_MAX_CHANGES = 100
WEBHOOK_MAX_BYTES = 4 * 1024 * 1024

type GitContext = Context[GitConfig, GitSecrets]


class GitConnector(Connector[GitConfig, GitSecrets]):
    manifest = Manifest(
        key="git",
        name="Git repository",
        description=(
            "Imports the documentation, and chosen source code, of any Git repository "
            "using HTTPS, ssh:// or scp-style (user@host:path) addresses."
        ),
        version=__version__,
        config_model=GitConfig,
        secrets_model=GitSecrets,
        capabilities={Capability.PULL, Capability.WEBHOOK, Capability.DISCOVERY},
        discovery_field="branch",
    )

    def __init__(self, *, local_remotes: Mapping[str, str] | None = None) -> None:
        """``local_remotes`` exists for tests only and cannot be reached from the settings.

        It maps https addresses of the settings to local repositories (a path, or a server on
        the loopback address) and lets git use the transports that needs. The connector Syna
        loads is built without arguments.
        """
        self._local_remotes = dict(local_remotes or {})

    # --- Setup ---------------------------------------------------------------

    async def check(self, ctx: GitContext) -> CheckResult:
        with await self._git(ctx) as git:
            try:
                refs = await git.ls_remote()
            except ConnectorError as error:
                if not git.host_fingerprint or git.host_fingerprint in error.message:
                    raise
                return CheckResult.failure(
                    f"{error.message} SSH host key fingerprint: {git.host_fingerprint}.",
                    fix=error.fix,
                )
        fingerprint = (
            f" SSH host key fingerprint: {git.host_fingerprint}." if git.host_fingerprint else ""
        )
        wanted = ctx.config.branch
        if not refs.heads:
            return CheckResult.failure(
                f"The repository is empty: it has no branch yet.{fingerprint}",
                fix="Push a first commit to the repository, then check again.",
            )
        if wanted and wanted not in refs.heads:
            default = f" ({refs.default})" if refs.default else ""
            return CheckResult.failure(
                f"The branch {wanted} does not exist in the repository.{fingerprint}",
                fix=(
                    f"Choose an existing branch, or leave it empty to use the default one{default}."
                ),
            )
        branch, _ = _branch_head(refs, wanted)
        which = "" if wanted else ", the default branch of the repository,"
        return CheckResult.success(
            f"Connected. The branch {branch}{which} can be read.{fingerprint}"
        )

    async def discover(self, ctx: GitContext) -> list[Resource]:
        with await self._git(ctx) as git:
            refs = await git.ls_remote()
        remote = _remote(ctx)
        names = sorted(
            (name for name in refs.heads if is_branch_name(name)),
            key=lambda name: (name != refs.default, name.lower()),
        )
        return [
            Resource(
                id=name,
                name=name,
                description="Default branch" if name == refs.default else None,
                url=remote.web_url,
            )
            for name in names
        ]

    async def estimate(self, ctx: GitContext) -> Estimate:
        config = ctx.config
        remote = _remote(ctx)
        with await self._git(ctx) as git:
            branch, _ = _branch_head(await git.ls_remote(), config.branch)
            cache = _cache(remote, ctx)
            async with cache.locked(LOCK_TIMEOUT):
                _, entries = await _snapshot(git, cache, branch, config, FETCH_TIMEOUT)
        selection = select_files(entries, config, remote.url)
        count = len(selection.files)
        note = f"{count} file{'' if count == 1 else 's'} of the branch {branch} would be imported."
        skipped = describe_skipped(selection, config)
        if skipped:
            note += f" {skipped}"
        note += " Binary files found while importing are skipped too."
        return Estimate(items=count, note=note)

    # --- Sync ------------------------------------------------------------------

    async def pull(self, ctx: GitContext) -> AsyncIterator[Event]:
        config = ctx.config
        remote = _remote(ctx)
        with await self._git(ctx) as git:
            branch, head = _branch_head(await git.ls_remote(), config.branch)
            scope = _scope(config, remote, branch)
            record = git.host_key_record or ctx.cursor.get("ssh_host_key")
            pin = {"ssh_host_key": record} if record else {}
            previous = ctx.cursor if ctx.cursor.get("v") == CURSOR_VERSION else {}
            cache = _cache(remote, ctx)
            if previous.get("scope") == scope and previous.get("commit") == head:
                baseline = {"scope": scope, "commit": head}
                try:
                    async with cache.locked(LOCK_TIMEOUT):
                        if cache.baseline() != baseline:
                            commit, _ = await _snapshot(git, cache, branch, config, FETCH_TIMEOUT)
                            if commit == head:
                                await git.update_ref(cache.path, SYNCED_REF, commit)
                                cache.save_baseline(baseline)
                except HostKeyError:
                    raise
                except (CacheProblem, OSError, ConnectorError):
                    ctx.logger.info("The cache could not record the synced commit")
                yield Checkpoint({**previous, **pin})
                return
            async with cache.locked(LOCK_TIMEOUT):
                commit, entries = await _snapshot(git, cache, branch, config, FETCH_TIMEOUT)
                selection = select_files(entries, config, remote.url)
                # Key of every file handled -> start of its blob id, prefixed with '-' when
                # the file could not be imported (binary, LFS).
                files: dict[str, str] = dict(previous.get("files") or {})
                if previous and previous.get("scope") != scope:
                    # The settings changed: whatever remains is emitted again.
                    files = {
                        key: "-" if value.startswith("-") else "" for key, value in files.items()
                    }
                state = {"v": CURSOR_VERSION, "scope": scope, "commit": None, "files": files, **pin}

                removed = [key for key in files if key not in selection.files]
                for key in removed:
                    if not files.pop(key).startswith("-"):
                        yield ItemDelete(external_id(key))
                if removed:
                    yield Checkpoint(state)

                pending = [
                    file
                    for file in selection.files.values()
                    if files.get(file.key, "").lstrip("-") != file.oid[:BLOB_PREFIX]
                ]
                binary: list[str] = []
                lfs: list[str] = []
                for start in range(0, len(pending), BATCH_SIZE):
                    batch = pending[start : start + BATCH_SIZE]
                    contents = await _read(git, cache, batch)
                    for file in batch:
                        reason = unreadable_reason(contents[file.oid])
                        if reason is not None:
                            (lfs if reason == "lfs" else binary).append(file.path)
                            if not files.get(file.key, "-").startswith("-"):
                                yield ItemDelete(file.external_id)
                            files[file.key] = "-" + file.oid[:BLOB_PREFIX]
                            continue
                        item = file_item(
                            file,
                            contents[file.oid],
                            config=config,
                            remote=remote,
                            branch=branch,
                            commit=commit,
                        )
                        yield ItemUpsert(item)
                        files[file.key] = file.oid[:BLOB_PREFIX]
                    yield Checkpoint(state)

                state["commit"] = commit
                skipped = describe_skipped(selection, config, binary=binary, lfs=lfs)
                if skipped:
                    ctx.logger.warning("%s", skipped)
                yield Checkpoint(state)
                try:
                    await git.update_ref(cache.path, SYNCED_REF, commit)
                    cache.save_baseline({"scope": scope, "commit": commit})
                except (CacheProblem, OSError):
                    ctx.logger.info("The cache could not record the synced commit")

    # --- Webhooks --------------------------------------------------------------

    async def authenticate_webhook(self, ctx: GitContext, request: WebhookRequest) -> str:
        secret = ctx.secrets.webhook_secret
        if secret is None:
            raise WebhookRejectedError(
                "This connection has no webhook secret, so incoming requests cannot be trusted.",
                fix=(
                    "Save a webhook secret in the connection and enter the same value in the "
                    "webhook settings of the Git host."
                ),
            )
        if not authentic(secret.get_secret_value(), request):
            raise WebhookRejectedError(
                "The request is not signed with the webhook secret of this connection.",
                fix=(
                    "Check that the webhook on the Git host uses the secret saved in the "
                    "connection."
                ),
            )
        return delivery_id(request)

    async def handle_webhook(self, ctx: GitContext, request: WebhookRequest) -> WebhookResult:
        delivery = await self.authenticate_webhook(ctx, request)
        payload = request.json()
        if is_ping(request):
            return WebhookResult(delivery_id=delivery)
        branches = pushed_branches(payload)
        wanted = ctx.config.branch
        if branches is not None and (not branches or (wanted and wanted not in branches)):
            return WebhookResult(delivery_id=delivery)
        try:
            async with asyncio.timeout(WEBHOOK_BUDGET):
                events = await self._pushed(ctx, branches)
        except HostKeyError:
            raise
        except (TimeoutError, ConnectorError, CacheProblem) as error:
            if isinstance(error, ConnectorError):
                reason = error.message
            elif isinstance(error, CacheProblem):
                reason = "the local copy of the repository could not be read"
            else:
                reason = "the Git host is slow"
            ctx.logger.warning("The push is left to the next sync: %s", reason)
            events = []
        return WebhookResult(events=events, delivery_id=delivery)

    async def _pushed(self, ctx: GitContext, branches: set[str] | None) -> list[ItemEvent]:
        """Changes between the last synced commit and the head of the branch, when small."""
        config = ctx.config
        remote = _remote(ctx)
        with await self._git(ctx, allow_enrollment=False) as git:
            branch, head = _branch_head(await git.ls_remote(), config.branch)
            if branches is not None and branch not in branches:
                return []
            scope = _scope(config, remote, branch)
            cache = _cache(remote, ctx)
            async with cache.locked(WEBHOOK_LOCK_TIMEOUT):
                baseline = cache.baseline()
                if not baseline or baseline.get("scope") != scope:
                    ctx.logger.info("No completed sync to compare the push with yet")
                    return []
                if baseline.get("commit") == head:
                    return []
                commit = await git.fetch(
                    cache.path,
                    branch,
                    max_bytes=config.max_download_mb * 1024 * 1024,
                    limit_mb=config.max_download_mb,
                    time_limit=WEBHOOK_BUDGET,
                )
                old = select_files(
                    await git.ls_tree(cache.path, str(baseline["commit"])), config, remote.url
                ).files
                new = select_files(await git.ls_tree(cache.path, commit), config, remote.url)
                changed = [
                    file
                    for key, file in new.files.items()
                    if key not in old or old[key].oid != file.oid
                ]
                removed = [key for key in old if key not in new.files]
                size = sum(file.size for file in changed)
                if len(changed) + len(removed) > WEBHOOK_MAX_CHANGES or size > WEBHOOK_MAX_BYTES:
                    ctx.logger.info("The push changes too much to be imported at once")
                    return []
                events: list[ItemEvent] = [ItemDelete(external_id(key)) for key in removed]
                contents = await git.read_blobs(
                    cache.path, [(file.oid, file.size) for file in changed]
                )
                for file in changed:
                    content = contents.get(file.oid)
                    if content is None or unreadable_reason(content):
                        events.append(ItemDelete(file.external_id))
                    else:
                        events.append(
                            ItemUpsert(
                                file_item(
                                    file,
                                    content,
                                    config=config,
                                    remote=remote,
                                    branch=branch,
                                    commit=commit,
                                )
                            )
                        )
                return events

    # --- Helpers ---------------------------------------------------------------

    async def _git(self, ctx: GitContext, *, allow_enrollment: bool = True) -> Git:
        """A git runner for the repository of the connection, after checking where it is."""
        remote = _remote(ctx)
        local = self._local_remotes.get(remote.url)
        if local is not None:
            location, pins, protocols = local, [], ("file", "http", "https")
        else:
            addresses = await resolve(remote)
            if remote.is_ssh:
                key = ctx.secrets.ssh_private_key
                if not key or not key.get_secret_value().strip():
                    raise InvalidConfigurationError(
                        "SSH requires a deploy key.",
                        fix="Save a read-only SSH deploy key without a passphrase in the secrets.",
                    )
                if not ctx.connection_id:
                    raise ConnectorError("SSH host verification requires a connection ID.")

                async def remember(record: str) -> None:
                    ctx.cursor["ssh_host_key"] = record
                    if ctx.persist_cursor is not None:
                        await ctx.persist_cursor()

                return Git(
                    remote.url,
                    ssh=SshTransport(
                        remote,
                        addresses,
                        key,
                        ctx.connection_id,
                        record=ctx.cursor.get("ssh_host_key"),
                        allow_enrollment=allow_enrollment,
                        established=bool(ctx.cursor),
                        remember=remember,
                    ),
                    logger=ctx.logger,
                )
            address_pin = pin(remote, addresses)
            location, pins, protocols = remote.url, [address_pin] if address_pin else [], ("https",)
        return Git(
            location,
            credentials=_credentials(ctx.secrets),
            pins=pins,
            protocols=protocols,
            logger=ctx.logger,
        )


def _remote(ctx: GitContext) -> RemoteUrl:
    try:
        return parse_url(ctx.config.url)
    except ValueError as error:
        raise InvalidConfigurationError(
            f"The repository address is not valid: {error}.",
            fix="Correct the address in the connection settings.",
        ) from None


def _credentials(secrets: GitSecrets) -> Credentials | None:
    username = secrets.username.get_secret_value() if secrets.username else ""
    password = secrets.password_or_token.get_secret_value() if secrets.password_or_token else ""
    if not (username or password):
        return None
    # Most hosts accept any user name with a token, but not an empty one.
    return Credentials(username or "git", password)


def _branch_head(refs: RemoteRefs, wanted: str) -> tuple[str, str]:
    """The branch to import and the commit at its head."""
    if not refs.heads:
        raise ConnectorError(
            "The repository is empty: it has no branch yet.",
            fix="Push a first commit to the repository; the import then starts on its own.",
        )
    if wanted:
        if wanted not in refs.heads:
            raise InvalidConfigurationError(
                f"The branch {wanted} does not exist in the repository.",
                fix="Choose an existing branch, or leave it empty to use the default one.",
            )
        return wanted, refs.heads[wanted]
    candidates = [refs.default, "main", "master"]
    if len(refs.heads) == 1:
        candidates.extend(refs.heads)
    for name in candidates:
        if name and name in refs.heads and is_branch_name(name):
            return name, refs.heads[name]
    raise InvalidConfigurationError(
        "The repository does not say which branch is its default.",
        fix="Choose the branch to import in the connection settings.",
    )


def _scope(config: GitConfig, remote: RemoteUrl, branch: str) -> str:
    """Fingerprint of everything that decides which files are imported and how."""
    settings = {
        "url": remote.url,
        "branch": branch,
        "documentation": config.documentation,
        "code": config.code,
        "code_paths": config.code_paths,
        "exclude_paths": config.exclude_paths,
        "max_file_kb": config.max_file_kb,
        "max_files": config.max_files,
        "link": web_template(config, remote),
        "visibility": config.visibility,
    }
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()[:16]


def _cache(remote: RemoteUrl, ctx: GitContext) -> RepositoryCache:
    identity = f"{ctx.connection_id or ''}\n{remote.url}\n{ctx.config.branch}"
    key = hashlib.sha256(identity.encode()).hexdigest()[:32]
    return RepositoryCache(key)


async def _snapshot(
    git: Git, cache: RepositoryCache, branch: str, config: GitConfig, time_limit: float
) -> tuple[str, list[TreeEntry]]:
    """Fetch the head of the branch into the cache and list its files.

    A cache that is missing, too large or unusable is replaced, once.
    """
    max_bytes = config.max_download_mb * 1024 * 1024
    for attempt in range(2):
        try:
            if cache.size() > max_bytes or not await git.is_repository(cache.path):
                cache.wipe()
                await git.init(cache.path)
            commit = await git.fetch(
                cache.path,
                branch,
                max_bytes=max_bytes,
                limit_mb=config.max_download_mb,
                time_limit=time_limit,
            )
            return commit, await git.ls_tree(cache.path, commit)
        except DownloadTooLarge:
            cache.wipe()
            raise
        except CacheProblem as problem:
            cache.wipe()
            if attempt:
                lines = [line for line in str(problem).splitlines() if line.strip()]
                detail = (lines[-1].strip() if lines else "no details")[:300]
                raise ConnectorError(
                    f"Git could not read the repository: {detail}",
                    fix="Check the address of the repository and try again.",
                ) from None
    raise AssertionError("unreachable")


async def _read(git: Git, cache: RepositoryCache, files: list[RepoFile]) -> dict[str, bytes]:
    try:
        contents = await git.read_blobs(cache.path, [(file.oid, file.size) for file in files])
    except CacheProblem:
        contents = {}
    if any(file.oid not in contents for file in files):
        cache.wipe()
        raise TransientError(
            "The local copy of the repository was damaged.",
            fix="Nothing to do: the next import downloads it again and resumes.",
        )
    return contents
