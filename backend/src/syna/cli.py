"""The ``syna`` command line: recovery and operator tasks that must not depend on the API.

    syna admin setup-token               print a new first-time setup token
    syna admin reset-password <email>    set a new password and end the user's sessions
    syna admin promote <email>           make a user an instance admin
    syna admin reset-two-step <email>    turn off the two-step verification of a locked-out user
    syna pages backfill-memory           mirror the pages that are not in the memory yet
    syna worker [--concurrency N] [--queue NAME ...]
                                         run background jobs until stopped
    syna search reindex [--workspace ID] [--embeddings]
                                         rebuild the search index in the worker
    syna mail test <address>             send a test e-mail with the SMTP settings
    syna push keys                       print a new key pair for push notifications

Commands talk to the database of ``SYNA_DATABASE_URL`` and record what they do
in the audit log with ``"via": "cli"``.
"""

import argparse
import asyncio
import getpass
import logging
import sys
import uuid
from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth import service as auth
from syna.auth import two_step
from syna.auth.models import User
from syna.config import get_settings
from syna.crypto import SecretKeyMismatch
from syna.db import SessionLocal, engine
from syna.extensions import load_extensions
from syna.instance import setup, users
from syna.jobs import worker
from syna.pages import mirror
from syna.search import indexing
from syna.workspaces.models import Workspace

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


async def backfill_page_memory(session: AsyncSession) -> str:
    total = 0
    while synced := await mirror.backfill(session):
        await session.commit()
        total += synced
    return f"{total} page(s) synced with the memory."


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


async def mail_test(address: str) -> str:
    """Send a test e-mail now; raise with the reason when it cannot be sent."""
    from syna import mail

    if not mail.configured():
        raise CommandError("E-mail is off: set SYNA_SMTP_HOST and the other SMTP settings")
    if not mail.deliverable(address):
        raise CommandError(f"{address} is a reserved address and never receives e-mail")
    try:
        await mail.send(mail.test_message(address))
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

    pages = groups.add_parser("pages", help="maintenance of pages")
    page_commands = pages.add_subparsers(dest="command", required=True)
    page_commands.add_parser(
        "backfill-memory", help="mirror the pages that are not in the memory yet"
    )

    search = groups.add_parser("search", help="search index")
    search_commands = search.add_subparsers(dest="command", required=True)
    reindex_parser = search_commands.add_parser(
        "reindex", help="rebuild the search index in the worker"
    )
    reindex_parser.add_argument("--workspace", type=uuid.UUID, help="only this workspace")
    reindex_parser.add_argument(
        "--embeddings", action="store_true", help="also compute every embedding again"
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
    return lambda session: promote(session, args.email)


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
    try:
        load_extensions()
        if args.group == "mail":
            print(asyncio.run(mail_test(args.address)))
            return 0
        print(asyncio.run(_run(_command(args))))
    except CommandError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
