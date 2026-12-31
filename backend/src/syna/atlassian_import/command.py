"""``syna atlassian``: what a backup of Jira or Confluence holds, bringing it in, and the
document that says how it went.

``analyse`` and ``verify`` need nothing: no database, no network, no account. The others work
on the database of the instance and are for whoever runs it.
"""

import argparse
import asyncio
import base64
import json
import sys
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from syna import pages as _pages_first  # noqa: F401
from syna.atlassian_import import analysis, batch, check_parity, parity, report
from syna.atlassian_import.archive import ArchiveRejected
from syna.atlassian_import.batch import Refused
from syna.atlassian_import.service import Failed, checked_reading
from syna.auth import service as auth
from syna.db import SessionLocal, engine
from syna.errors import ApiError
from syna.workspaces.models import Workspace

LANGUAGES = ("en", "it")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="command", required=True)

    one = commands.add_parser(
        "analyse",
        help="say what is in a backup and what would come across, importing nothing",
        description="Reads a backup of Jira or Confluence Data Center and says what comes "
        "across the same, what in another form and what does not, who would read less, how long "
        "it takes and what it costs today. It needs no database, no network and no account, and "
        "sends nothing anywhere.",
    )
    _backup(one)
    one.add_argument("--json", type=Path, dest="json_path", help="write the whole result here")
    one.add_argument("--html", type=Path, dest="html_path", help="write a page to read or print")
    one.add_argument("--language", choices=LANGUAGES, default="en", help="of the page")
    one.add_argument(
        "--users", type=_positive, help="people who pay a licence (default: the active accounts)"
    )
    one.add_argument(
        "--price",
        type=float,
        help="what you pay in a year for this product (default: the public list price)",
    )
    one.add_argument("--currency", default="USD", help="of --price and --syna-yearly")
    one.add_argument(
        "--syna-yearly", type=float, help="what a server and support would cost you in a year"
    )
    one.add_argument(
        "--minutes",
        type=float,
        default=10,
        help="time given to converting pages; of those left only the macros are read (default 10)",
    )
    one.add_argument("--processes", type=_positive, help="how many work together")
    one.add_argument(
        "--work-dir",
        type=Path,
        help="a disk with room for the index of the backup, removed at the end (default: the "
        "temporary folder)",
    )

    one = commands.add_parser(
        "import",
        help="bring a backup in, here and now",
        description="Brings a backup into a workspace. It may be stopped at any moment: the "
        "same command goes on from there.",
    )
    _backup(one)
    one.add_argument("--workspace", required=True, help="its id, or its name in the address")
    one.add_argument(
        "--as", required=True, dest="admin", metavar="EMAIL", help="an admin of the workspace"
    )
    which = one.add_mutually_exclusive_group()
    which.add_argument(
        "--places",
        type=_keys,
        metavar="KEY,KEY",
        help="only these spaces or projects (default: all but the archived and personal ones)",
    )
    which.add_argument("--all", action="store_true", help="the archived and personal ones too")
    one.add_argument(
        "--open",
        type=_keys,
        default=(),
        metavar="KEY,KEY",
        help="those of them that are for the whole workspace, or * for all: only the ones "
        "everybody with an account read, and those whose readers the backup does not tell. "
        "Without it they are for the people the source knows",
    )
    one.add_argument(
        "--people",
        type=Path,
        metavar="CSV",
        help="who joins first: email, and if wanted role and username. Who has no account is "
        "invited",
    )
    one.add_argument(
        "--accept-unknown-restrictions",
        action="store_true",
        help="go on though the backup has restrictions that do not say which page they are for: "
        "more people may read those pages here than there",
    )
    one.add_argument(
        "--people-still-active",
        action="store_true",
        help="who the backup names could still log in there: for one that does not say who had "
        "left, as that of one space. Without it none of them comes in",
    )
    one.add_argument("--report", type=Path, help="write what became of each kind here (JSON)")
    one.add_argument("--parity", type=Path, metavar="DIR", help="write the parity document here")
    _about(one)

    one = commands.add_parser(
        "batch",
        help="bring in the backups of many customers, a workspace each",
        description="The file says who the customers are, as in the guide of the import. A "
        "customer that fails leaves the others alone. It may be stopped at any moment: the same "
        "command goes on from there.",
    )
    one.add_argument("file", type=Path, metavar="FILE.toml")

    one = commands.add_parser(
        "parity",
        help="write the parity document of an import that ended",
        description="Reads the backup again, counts what is in the workspace now, and signs "
        "what it found with the key of this instance.",
    )
    # How it was read is written on the import.
    _backup(one, reading=False)
    one.add_argument("--import", required=True, type=uuid.UUID, dest="import_id", metavar="ID")
    one.add_argument("--output", required=True, type=Path, metavar="DIR")
    _about(one)

    one = commands.add_parser("verify", help="check a parity document, and do its sums again")
    check_parity.options(one)

    one = commands.add_parser("key", help="print the public key this instance signs with")
    one.add_argument(
        "--import",
        dest="import_id",
        type=uuid.UUID,
        metavar="ID",
        help="print the secret of an import instead: who has it and the document can look for "
        "words and names in it, so give it only to who may read the whole backup",
    )


def _backup(parser: argparse.ArgumentParser, *, reading: bool = True) -> None:
    parser.add_argument("backup", type=Path, help="the ZIP, or the folder it was unpacked in")
    parser.add_argument(
        "--attachments", type=Path, metavar="DIR", help="their folder, when they are apart"
    )
    if not reading:
        return
    parser.add_argument(
        "--timezone",
        metavar="Europe/Rome",
        help="of the server the backup is of, which often does not say it: its dates depend on it",
    )
    parser.add_argument(
        "--nested-groups",
        action="store_true",
        default=None,
        help="who is in a group that is inside another one is in that one too: only if the "
        "source had it on, or people would read more than there",
    )


def _reading(args: argparse.Namespace) -> dict[str, Any]:
    return {"timezone": args.timezone, "nested_groups": args.nested_groups}


def _about(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--integrator", metavar="NAME", help="on the document: who did the work")
    parser.add_argument("--customer", metavar="NAME", help="on the document: for whom")
    parser.add_argument(
        "--language",
        choices=LANGUAGES,
        help="of the document, which is else in English, and of the few words an import adds, "
        "which are else in the language of the admin",
    )


def _positive(text: str) -> int:
    if (value := int(text)) < 1:
        raise argparse.ArgumentTypeError("at least 1")
    return value


def _keys(text: str) -> tuple[str, ...]:
    return tuple(key.strip() for key in text.split(",") if key.strip())


def _say(line: str) -> None:
    print(f"{datetime.now(UTC):%H:%M:%S} {line}", file=sys.stderr, flush=True)


# --- Without a database -----------------------------------------------------


def _analyse(args: argparse.Namespace) -> int:
    options = analysis.Options(
        users=args.users,
        yearly=args.price,
        currency=args.currency.upper(),
        syna_yearly=args.syna_yearly,
        minutes=args.minutes,
        processes=args.processes,
        reading=checked_reading(**_reading(args)),
    )
    if not args.backup.exists():
        raise Refused(f"There is no backup at {args.backup}")
    if args.attachments is not None and not args.attachments.is_dir():
        raise Refused(f"There is no folder at {args.attachments}")
    with tempfile.TemporaryDirectory(prefix="syna-analyse-", dir=args.work_dir) as folder:
        found = analysis.analyse(
            args.backup.resolve(), Path(folder), args.attachments, options, notify=_say
        ).found
    if args.json_path:
        args.json_path.write_text(json.dumps(found, ensure_ascii=False, indent=1), "utf-8")
    if args.html_path:
        args.html_path.write_text(report.analysis(found, args.language), "utf-8")
    print(report.analysis_text(found, args.language))
    return 0


def _verify(args: argparse.Namespace) -> int:
    return check_parity.run(
        args.path,
        public_key=args.public_key,
        backup=args.backup,
        secret=args.secret,
        content=args.content,
    )


# --- On the instance --------------------------------------------------------


async def _workspace(name: str) -> uuid.UUID:
    try:
        which = Workspace.id == uuid.UUID(name)
    except ValueError:
        which = Workspace.slug == name
    async with SessionLocal() as session:
        found = await session.scalar(select(Workspace.id).where(which))
    if found is None:
        raise Refused(f"There is no workspace {name}")
    return found


async def _account(email: str) -> uuid.UUID:
    async with SessionLocal() as session:
        user = await auth.get_user_by_email(session, email.strip().lower())
    if user is None:
        raise Refused(f"No account has the email {email}")
    return user.id


def _named(args: argparse.Namespace) -> parity.About:
    return parity.About(args.integrator, args.customer, args.language or "en")


async def _import(args: argparse.Namespace) -> int:
    workspace_id, admin_id = await _workspace(args.workspace), await _account(args.admin)
    people = batch.Joined()
    if args.people is not None:
        people = await batch.bring_people(workspace_id, admin_id, batch.read_people(args.people))
        _say(f"{len(people.joined)} people joined, {len(people.invited)} were invited")
        for email, link in people.links.items():
            print(f"{email}: {link}")
    job = batch.Job(
        workspace_id=workspace_id,
        admin_id=admin_id,
        backup=args.backup,
        attachments=args.attachments,
        places=args.places,
        everything=args.all,
        open_places=args.open,
        authors=people.authors,
        reading=_reading(args),
        accept_unknown=args.accept_unknown_restrictions,
        people_active=args.people_still_active,
        language=args.language,
    )
    ended = await batch.bring_in(job, _say)
    if args.report is not None:
        written = {"import_id": str(ended.import_id), "report": ended.report}
        args.report.write_text(json.dumps(written, indent=1), "utf-8")
    print(f"Import {ended.import_id} is done.")
    print(report.counts_text(ended.report, args.language or "en"))
    if args.parity is not None:
        _say("Counting again, for the parity document")
        document = await parity.make(
            ended.import_id, args.backup, args.parity, _named(args), apart=args.attachments
        )
        print(f"Parity document: {document}")
    return 0


async def _parity(args: argparse.Namespace) -> int:
    try:
        document = await parity.make(
            args.import_id, args.backup, args.output, _named(args), apart=args.attachments
        )
    except parity.NotDone:
        raise Refused(f"There is no import {args.import_id} that ended") from None
    print(f"Parity document: {document}")
    return 0


async def _batch(args: argparse.Namespace) -> int:
    wanted = batch.read_batch(args.file)
    for warning in wanted.warnings:
        _say(f"Warning: {warning}")
    results = await batch.run_batch(wanted, _say)
    print(batch.table(results))
    return 0 if all(one.state == "done" for one in results) else 1


async def _key(args: argparse.Namespace) -> int:
    if args.import_id is not None:
        async with SessionLocal() as session:
            secret = await parity.secret_of(session, args.import_id)
            await session.commit()
        if secret is None:
            raise Refused(f"There is no import {args.import_id}")
        print(base64.b64encode(secret).decode())
        _say("Give it only to who may read the whole backup, and never with the document")
        return 0
    async with SessionLocal() as session:
        key = parity.public_of(await parity.signing_key(session))
        await session.commit()
    print(key)
    if parity.is_trial():
        print("This instance uses the secret key of development: not for a real document.")
    return 0


_COMMANDS: dict[str, Callable[[argparse.Namespace], Awaitable[int]]] = {
    "import": _import,
    "batch": _batch,
    "parity": _parity,
    "key": _key,
}


async def _run(args: argparse.Namespace) -> int:
    try:
        return await _COMMANDS[args.command](args)
    finally:
        await engine.dispose()


def main(args: argparse.Namespace) -> int:
    try:
        if args.command == "analyse":
            return _analyse(args)
        if args.command == "verify":
            return _verify(args)
        return asyncio.run(_run(args))
    except (Refused, ArchiveRejected, Failed) as error:
        print(f"error: {batch.REASONS.get(str(error), str(error))}", file=sys.stderr)
    except ApiError as error:
        print(f"error: {error.detail}", file=sys.stderr)
    except KeyboardInterrupt:
        print("Stopped. The same command goes on from there.", file=sys.stderr)
        return 130
    return 1


__all__ = ["add_arguments", "main"]
