"""The ``syna`` command line: recovery and operator tasks that must not depend on the API.

    syna admin setup-token               print a new first-time setup token
    syna admin reset-password <email>    set a new password and end the user's sessions
    syna admin promote <email>           make a user an instance admin
    syna admin reset-two-step <email>    turn off the two-step verification of a locked-out user
    syna admin remove-passkeys <email>   remove the passkeys of a user who lost a device, and
                                         end the sessions opened with them
    syna pages backfill-memory           mirror the pages that are not in the memory yet
    syna pages restore-latest-revision --page ID [--page ID ...] [--dry-run]
                                         recover missing blocks from the latest page revisions
    syna worker [--concurrency N] [--queue NAME ...]
                                         run background jobs until stopped
    syna search reindex [--workspace ID] [--embeddings]
                                         rebuild the search index in the worker
    syna backup create [--output PATH]   write the database, the stored files and a manifest
    syna backup verify PATH              check an archive without touching any database
    syna backup restore PATH [--force]   restore an archive into an empty instance (syna.backup)
    syna demo seed [--language en|it] [--password P] [--reset-passwords]
                   [--json PATH] [--force]
                                         demo accounts and the sample company, to try Syna
    syna demo remove [--force]           deactivate the demo accounts, remove their workspace
    syna sample top-up [--workspace ID]  add what a sample workspace lacks of the sample company,
                                         changing nothing that is there (safe to run twice)
    syna exam [--model scripted|local|configured] [--json PATH] [--compare PATH]
                                         ask the questions of the exam and check the answers, on
                                         an invented company in a database of its own
    syna atlassian analyse BACKUP [--attachments DIR] [--json PATH] [--html PATH]
                                         say what is in a backup of Jira or Confluence and what
                                         would come across; no database, no network
    syna atlassian import BACKUP --workspace ID --as EMAIL [--parity DIR]
                                         bring one in, here and now; run again it goes on
    syna atlassian batch FILE.toml       many customers, a workspace each
    syna atlassian parity BACKUP --import ID --output DIR
                                         count again what came across, and sign it
    syna atlassian verify DOCUMENT [--backup BACKUP] [--public-key KEY]
                                         check such a document
    syna atlassian key                   print the public key this instance signs with
    syna mail test <address>             send a test e-mail with the SMTP settings
    syna push keys                       print a new key pair for push notifications

Commands talk to the database of ``SYNA_DATABASE_URL`` and record what they do
in the audit log with ``"via": "cli"``.
"""

import argparse
import asyncio
import getpass
import json
import logging
import os
import sys
import textwrap
import uuid
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from fastapi import HTTPException
from pycrdt import Doc
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import backup, domains, events, permissions
from syna.atlassian_import import command as atlassian
from syna.auth import passkeys, two_step
from syna.auth import service as auth
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.config import get_settings
from syna.crypto import SecretKeyMismatch
from syna.db import SessionLocal, engine
from syna.errors import ApiError
from syna.exam import command as exam
from syna.extensions import load_extensions
from syna.instance import setup, users
from syna.jobs import worker
from syna.pages import document, mirror, reading, realtime, revisions
from syna.pages import service as pages
from syna.pages.models import DOCUMENT_KINDS, Page, PageRevision
from syna.sample import demo, topup
from syna.search import indexing
from syna.workspaces.models import Role, Workspace

MIN_PASSWORD_LENGTH = 8


class CommandError(Exception):
    """A problem to report to the operator, without a traceback."""


async def _user(session: AsyncSession, email: str) -> User:
    user = await auth.get_user_by_email(session, email.strip().lower())
    if user is None:
        raise CommandError(f"No account has the email {email}")
    return user


async def setup_token(session: AsyncSession) -> str:
    """A new setup token: only the hash of the previous one is stored, so it cannot be read back."""
    if not await setup.setup_required(session):
        raise CommandError("The instance is already set up: no setup token is needed")
    if get_settings().setup_token:
        return "The setup token is the value of SYNA_SETUP_TOKEN."
    return await setup.new_setup_token(session)


async def reset_password(session: AsyncSession, email: str, password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise CommandError(f"The password must have at least {MIN_PASSWORD_LENGTH} characters")
    user = await _user(session, email)
    await auth.set_password(session, user, password)
    await events.emit(
        session,
        "user.reset_password",
        target_type="user",
        target_id=user.id,
        metadata={"email": user.email, "via": "cli"},
    )
    return f"Password of {user.email} changed; their browser sessions were ended."


async def promote(session: AsyncSession, email: str) -> str:
    user = await _user(session, email)
    if user.is_instance_admin:
        return f"{user.email} is already an instance admin."
    await users.grant_instance_admin(session, user, via="cli")
    return f"{user.email} is now an instance admin."


async def reset_two_step(session: AsyncSession, email: str) -> str:
    user = await _user(session, email)
    if not await two_step.reset(session, await two_step.lock_user(session, user.id), via="cli"):
        return f"Two-step verification of {user.email} is already off."
    return f"Two-step verification of {user.email} is off: they can set it up again."


async def remove_passkeys(session: AsyncSession, email: str) -> str:
    user = await _user(session, email)
    removed, ended = await passkeys.remove_all(
        session, await two_step.lock_user(session, user.id), via="cli"
    )
    if not removed and not ended:
        return f"{user.email} has no passkeys."
    return (
        f"Passkeys of {user.email} removed: {removed}; sessions opened with a passkey "
        f"ended: {ended}. Their password and two-step verification are unchanged."
    )


async def backfill_page_memory(session: AsyncSession) -> str:
    total = 0
    while synced := await mirror.backfill(session):
        await session.commit()
        total += synced
    return f"{total} page(s) synced with the memory."


async def _recovery_access(session: AsyncSession, page_id: uuid.UUID) -> pages.PageAccess:
    # Find the tenancy to look up eligible editors. Content and revisions are read through
    # the selected editor's current scope; the restore is recorded as an operator action.
    tenancy = (
        await session.execute(select(Page.workspace_id, Page.project_id).where(Page.id == page_id))
    ).one_or_none()
    if tenancy is not None:
        scope = permissions.workspace_access_overview(tenancy.workspace_id).subquery()
        editors = await session.scalars(
            select(scope.c.user_id)
            .where(
                scope.c.project_id == tenancy.project_id,
                scope.c.role.in_((Role.OWNER, Role.ADMIN, Role.EDITOR)),
            )
            .order_by(scope.c.clearance_rank.desc(), scope.c.user_id)
        )
        for user_id in editors:
            principal = await principal_of_user(session, user_id, include_active_sessions=True)
            found = await pages.find_page(session, principal, page_id)
            if found is not None and found.access.role.at_least(Role.EDITOR):
                if found.page.trashed_at is not None or found.page.kind not in DOCUMENT_KINDS:
                    break
                return found
    raise ApiError(404, "page.not_found", "No editable document page was found.")


async def restore_latest_page_revisions(
    session: AsyncSession, page_ids: Sequence[uuid.UUID], *, dry_run: bool = False
) -> str:
    # Register the same content-change subscribers as an API restore, including public links.
    domains.routers()

    def restore(doc: Doc, source: PageRevision) -> None:
        revisions.restore_document(doc, source.state, require_missing=True)

    lines = []
    failed = False
    for page_id in dict.fromkeys(page_ids):
        try:
            found = await _recovery_access(session, page_id)
            if dry_run:
                source = await pages.latest_revision(session, found.principal, page_id)
                current = await pages.current_revision_state(session, found)
                await reading.require_writable(session, page_id)
                pages.require_restorable_level(found, source)
                restore(document.load(current.state), source)
                lines.append(f"{page_id}: would restore revision {source.id}.")
            else:
                version = await realtime.rooms.restore(found, None, restore)
                lines.append(f"{page_id}: restored the latest revision as version {version}.")
        except HTTPException as exc:
            already_present = (
                isinstance(exc, ApiError) and exc.code == "page.revision_already_present"
            )
            failed |= not already_present
            lines.append(f"{page_id}: skipped. {exc.detail}")
        except (realtime.PageGone, realtime.DocumentTooLarge) as exc:
            failed = True
            detail = str(exc) if isinstance(exc, realtime.DocumentTooLarge) else "Page not found."
            lines.append(f"{page_id}: skipped. {detail}")
    message = "\n".join(lines)
    if failed:
        raise CommandError(message)
    return message


async def reindex(
    session: AsyncSession, workspace_id: uuid.UUID | None, *, embeddings: bool = False
) -> str:
    if workspace_id is not None and await session.get(Workspace, workspace_id) is None:
        raise CommandError(f"No workspace has the id {workspace_id}")
    await indexing.request_reindex(session, workspace_id, embeddings=embeddings)
    await events.emit(
        session,
        "search.reindex",
        workspace_id=workspace_id,
        target_type="workspace" if workspace_id else "instance",
        target_id=workspace_id,
        metadata={"embeddings": embeddings, "via": "cli"},
    )
    scope = f"workspace {workspace_id}" if workspace_id else "every workspace"
    return f"The search index of {scope} will be rebuilt by the worker."


# --- Demo -------------------------------------------------------------------

_DEMO_COLUMNS = (("Name", 20), ("Email", 21), ("Role", 26), ("What to try", 44), ("Password", 0))


def _demo_table(result: demo.DemoResult) -> str:
    rows = [
        (a.name, a.email, a.role, a.try_this, a.password or "(unchanged)") for a in result.accounts
    ]
    lines = [
        "These are DEMO accounts with known passwords, for trying Syna locally.",
        "Do not use them for real work: `syna demo remove` deactivates them.",
        "",
        f"Sample workspace: {result.workspace_name} ({result.workspace_id})",
        "",
        "  ".join(title.ljust(width) for title, width in _DEMO_COLUMNS).rstrip(),
        "  ".join("-" * (width or 20) for _, width in _DEMO_COLUMNS),
    ]
    for row in rows:
        cells = [
            textwrap.wrap(value, width) if width else [value]
            for value, (_, width) in zip(row, _DEMO_COLUMNS, strict=True)
        ]
        for line in range(max(len(cell) for cell in cells)):
            parts = [
                (cell[line] if line < len(cell) else "").ljust(width)
                for cell, (_, width) in zip(cells, _DEMO_COLUMNS, strict=True)
            ]
            lines.append("  ".join(parts).rstrip())
    lines.append("")
    if result.token:
        lines.append(
            f"Agent token (read-only, up to the Internal level, {result.workspace_name} only):"
        )
        lines.append(f"  {result.token}")
    else:
        lines.append(
            "Agent token: created earlier and not shown again (--reset-passwords replaces it)."
        )
    if any(account.password is None for account in result.accounts):
        lines.append("")
        lines.append(
            "Passwords marked (unchanged) were shown when the accounts were created; "
            "--reset-passwords sets new ones."
        )
    return "\n".join(lines)


def _write_private(path: str, data: dict) -> None:
    """Write a file only its owner can read, whatever existed at that path."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(descriptor, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def _refuse_production(force: bool) -> None:
    if demo.is_production() and not force:
        raise CommandError(
            "This instance is configured for production (its own SYNA_SECRET_KEY, or an https "
            "address). Demo accounts have passwords printed in a terminal: run with --force "
            "only if you really want them here."
        )


async def demo_seed(
    session: AsyncSession,
    *,
    language: str = "en",
    password: str | None = None,
    reset_passwords: bool = False,
    json_path: str | None = None,
    force: bool = False,
) -> str:
    _refuse_production(force)
    if password is not None and len(password) < MIN_PASSWORD_LENGTH:
        raise CommandError(f"The password must have at least {MIN_PASSWORD_LENGTH} characters")
    try:
        result = await demo.seed(
            session, language=language, password=password, reset_passwords=reset_passwords
        )
    except demo.DemoError as error:
        raise CommandError(str(error)) from None
    if json_path:
        _write_private(json_path, result.as_json())
    table = _demo_table(result)
    return f"{table}\n\nAlso written to {json_path} (readable by you only)." if json_path else table


async def demo_remove(session: AsyncSession, *, force: bool = False) -> str:
    _refuse_production(force)
    return "\n".join(await demo.remove(session))


def _top_up_lines(lines: Sequence[topup.Line]) -> list[str]:
    marks = {"added": "added  ", "exists": "there  ", "skipped": "skipped"}
    return [
        f"  {marks[line.outcome]}  {line.kind}: {line.title}"
        + (f" ({line.reason})" if line.reason else "")
        for line in lines
    ]


async def sample_top_up(session: AsyncSession, workspace_id: uuid.UUID | None) -> str:
    """Add what an existing sample workspace lacks: see ``syna.sample.topup``."""
    if workspace_id is None:
        samples = await topup.find_samples(session)
        if len(samples) != 1:
            listed = "".join(
                f"\n  {workspace.id}  {workspace.name} (owner {owner.email})"
                for workspace, owner in samples
            )
            raise CommandError(
                "There is no sample workspace here."
                if not samples
                else f"There are {len(samples)} sample workspaces: pass --workspace ID.{listed}"
            )
        workspace_id = samples[0][0].id
    try:
        result = await topup.top_up(session, workspace_id)
    except topup.TopUpError as error:
        done = _top_up_lines(error.lines)
        raise CommandError(
            "\n".join([str(error), *done, "What was added is kept: run it again to continue."])
        ) from None
    summary = (
        f"{result.count('added')} added, {result.count('exists')} already there, "
        f"{result.count('skipped')} skipped."
    )
    return "\n".join(
        [
            f"Sample workspace {result.workspace_name} ({result.workspace_id}):",
            *_top_up_lines(result.lines),
            summary,
            "Nothing that was there has been changed or removed. The worker mirrors the new "
            "text into the search index in the next minutes.",
        ]
    )


async def mail_test(address: str) -> str:
    """Send a test e-mail now; raise with the reason when it cannot be sent."""
    from syna import mail

    if not mail.configured():
        raise CommandError("E-mail is off: set SYNA_SMTP_HOST and the other SMTP settings")
    if not mail.deliverable(address):
        raise CommandError(f"{address} is a reserved address and never receives e-mail")
    try:
        await mail.send(mail.test_message(address, "en"))
    except mail.MailError as error:
        raise CommandError(f"The e-mail could not be sent: {error}") from None
    return f"A test e-mail was sent to {address}."


def _read_password() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    password = getpass.getpass("New password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise CommandError("The passwords do not match")
    return password


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="syna", description="Syna command line.")
    groups = parser.add_subparsers(dest="group", required=True)
    admin = groups.add_parser("admin", help="recovery and operator tasks")
    commands = admin.add_subparsers(dest="command", required=True)

    commands.add_parser(
        "setup-token", help="print a new first-time setup token (the previous one stops working)"
    )

    reset = commands.add_parser(
        "reset-password", help="set a new password (prompted, or read from standard input)"
    )
    reset.add_argument("email")

    promote_parser = commands.add_parser("promote", help="make a user an instance admin")
    promote_parser.add_argument("email")

    reset_two_step_parser = commands.add_parser(
        "reset-two-step", help="turn off the two-step verification of a locked-out user"
    )
    reset_two_step_parser.add_argument("email")

    remove_passkeys_parser = commands.add_parser(
        "remove-passkeys", help="remove the passkeys of a user who lost a device"
    )
    remove_passkeys_parser.add_argument("email")

    pages = groups.add_parser("pages", help="maintenance of pages")
    page_commands = pages.add_subparsers(dest="command", required=True)
    page_commands.add_parser(
        "backfill-memory", help="mirror the pages that are not in the memory yet"
    )
    restore_parser = page_commands.add_parser(
        "restore-latest-revision", help="recover missing blocks from the latest page revision"
    )
    restore_parser.add_argument(
        "--page", type=uuid.UUID, action="append", required=True, help="repeat for each page id"
    )
    restore_parser.add_argument("--dry-run", action="store_true", help="preview the recovery")

    search = groups.add_parser("search", help="search index")
    search_commands = search.add_subparsers(dest="command", required=True)
    reindex_parser = search_commands.add_parser(
        "reindex", help="rebuild the search index in the worker"
    )
    reindex_parser.add_argument("--workspace", type=uuid.UUID, help="only this workspace")
    reindex_parser.add_argument(
        "--embeddings", action="store_true", help="also compute every embedding again"
    )

    backup_parser = groups.add_parser("backup", help="back up and restore the instance")
    backup_commands = backup_parser.add_subparsers(dest="command", required=True)
    create = backup_commands.add_parser(
        "create", help="write the database, the stored files and a manifest to an archive"
    )
    create.add_argument(
        "--output",
        type=Path,
        help="the archive to write, or a folder for it (default: the current folder)",
    )
    verify = backup_commands.add_parser(
        "verify", help="check an archive without touching any database"
    )
    verify.add_argument("path", type=Path, help="the archive to check")
    restore = backup_commands.add_parser(
        "restore", help="restore an archive into an empty database and blob store"
    )
    restore.add_argument("path", type=Path, help="the archive to restore")
    restore.add_argument(
        "--force",
        action="store_true",
        help="replace a database that holds data and write over the blob store "
        "(stop the api and the worker first)",
    )

    demo_parser = groups.add_parser("demo", help="demo accounts and sample data, to try Syna")
    demo_commands = demo_parser.add_subparsers(dest="command", required=True)
    seed_parser = demo_commands.add_parser(
        "seed", help="create the demo accounts and the sample company (idempotent)"
    )
    seed_parser.add_argument(
        "--language", choices=("en", "it"), default="en", help="language of the sample content"
    )
    seed_parser.add_argument(
        "--password", help="one password for every new demo account instead of random ones"
    )
    seed_parser.add_argument(
        "--reset-passwords",
        action="store_true",
        help="set new passwords for existing demo accounts and replace the agent token",
    )
    seed_parser.add_argument(
        "--json", dest="json_path", help="also write the accounts to this file (mode 600)"
    )
    seed_parser.add_argument(
        "--force", action="store_true", help="run even on an instance configured for production"
    )
    remove_parser = demo_commands.add_parser(
        "remove", help="deactivate the demo accounts and remove the sample company they use"
    )
    remove_parser.add_argument(
        "--force", action="store_true", help="run even on an instance configured for production"
    )

    sample_parser = groups.add_parser("sample", help="the sample workspace")
    sample_commands = sample_parser.add_subparsers(dest="command", required=True)
    top_up_parser = sample_commands.add_parser(
        "top-up",
        help="add what a sample workspace lacks of the sample company (conversations, "
        "databases, a nested whiteboard, pages that embed them), changing nothing that exists",
    )
    top_up_parser.add_argument(
        "--workspace", type=uuid.UUID, help="the sample workspace (default: the only one)"
    )

    exam.add_arguments(
        groups.add_parser(
            "exam",
            help="measure search and Ask with questions on an invented company",
            description="Asks about 100 questions on an invented company and checks the answers. "
            "Works in a database made for it on the same server and dropped at the end.",
        )
    )

    atlassian.add_arguments(
        groups.add_parser("atlassian", help="backups of Jira and Confluence Data Center")
    )

    mail_parser = groups.add_parser("mail", help="outgoing e-mail")
    mail_commands = mail_parser.add_subparsers(dest="command", required=True)
    mail_test_parser = mail_commands.add_parser("test", help="send a test e-mail")
    mail_test_parser.add_argument("address")

    push_parser = groups.add_parser("push", help="push notifications")
    push_commands = push_parser.add_subparsers(dest="command", required=True)
    push_commands.add_parser("keys", help="print a new application server key pair")

    worker_parser = groups.add_parser("worker", help="run background jobs until stopped")
    worker_parser.add_argument(
        "--concurrency", type=int, default=4, help="jobs run at the same time (default 4)"
    )
    worker_parser.add_argument(
        "--queue", action="append", dest="queues", help="only this queue (repeatable)"
    )
    return parser


def _command(args: argparse.Namespace) -> Callable[[AsyncSession], Awaitable[str]]:
    if args.group == "demo" and args.command == "seed":
        return lambda session: demo_seed(
            session,
            language=args.language,
            password=args.password,
            reset_passwords=args.reset_passwords,
            json_path=args.json_path,
            force=args.force,
        )
    if args.group == "demo":
        return lambda session: demo_remove(session, force=args.force)
    if args.group == "sample":
        return lambda session: sample_top_up(session, args.workspace)
    if args.group == "pages" and args.command == "restore-latest-revision":
        return lambda session: restore_latest_page_revisions(
            session, args.page, dry_run=args.dry_run
        )
    if args.group == "pages":
        return backfill_page_memory
    if args.command == "reindex":
        return lambda session: reindex(session, args.workspace, embeddings=args.embeddings)
    if args.command == "setup-token":
        return setup_token
    if args.command == "reset-password":
        password = _read_password()
        return lambda session: reset_password(session, args.email, password)
    if args.command == "reset-two-step":
        return lambda session: reset_two_step(session, args.email)
    if args.command == "remove-passkeys":
        return lambda session: remove_passkeys(session, args.email)
    return lambda session: promote(session, args.email)


def _backup(args: argparse.Namespace) -> str:
    if args.command == "create":
        return backup.create(args.output)
    if args.command == "verify":
        return backup.verify(args.path.resolve())
    return backup.restore(
        args.path.resolve(), force=args.force, notify=lambda line: print(line, file=sys.stderr)
    )


async def _run(command: Callable[[AsyncSession], Awaitable[str]]) -> str:
    try:
        async with SessionLocal() as session:
            message = await command(session)
            await session.commit()
            return message
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.group == "worker":
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
        )
        try:
            asyncio.run(worker.run(concurrency=args.concurrency, queues=args.queues))
        except SecretKeyMismatch as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        return 0
    if args.group == "push":
        from syna.notifications import webpush

        public, private = webpush.generate_keys()
        print("# Push notifications: add these lines to the environment file.")
        print(f"SYNA_VAPID_PUBLIC_KEY={public}")
        print(f"SYNA_VAPID_PRIVATE_KEY={private}")
        print("SYNA_VAPID_SUBJECT=mailto:<an address of the operator>")
        return 0
    if args.group == "exam":
        return exam.main(args)
    try:
        if args.group == "backup":
            print(_backup(args))
            return 0
        load_extensions()
        # What a change ends elsewhere (links, live connections) is up to the domains: they
        # listen once they are imported, as in the API.
        domains.routers()
        if args.group == "atlassian":
            return atlassian.main(args)
        if args.group == "mail":
            print(asyncio.run(mail_test(args.address)))
            return 0
        print(asyncio.run(_run(_command(args))))
    except (CommandError, backup.BackupError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
