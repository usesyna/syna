"""``syna exam``: the options, and the database made for each run.

The exam runs in a process of its own (``python -m syna.exam``) whose ``SYNA_DATABASE_URL`` is
the new database, so nothing in it can reach the real one.
"""

import argparse
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy import make_url

from syna.config import get_settings
from syna.exam import report
from syna.exam.models import ModelError, choose, describe

PREFIX = "syna_exam_"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--model",
        choices=("scripted", "local", "configured"),
        default="scripted",
        help="who answers: a script, free and always the same (default); a model on this "
        "computer or network, with --url and --chat-model; the model configured in the "
        "environment of the server, which may cost money",
    )
    parser.add_argument("--url", help="local model: its OpenAI-compatible address, ending in /v1")
    parser.add_argument("--chat-model", help="local model: the name of the model that answers")
    parser.add_argument(
        "--embedding-model",
        help="local model: the name of the one that makes vectors (default: search by words)",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        choices=range(1, 11),
        metavar="N",
        help="how many times to ask each question (default: 1 with the script, 3 with a model, "
        "which does not always answer the same)",
    )
    parser.add_argument("--json", type=Path, dest="json_path", help="write the whole result here")
    parser.add_argument(
        "--compare", type=Path, help="show what changed since this earlier result (a JSON file)"
    )
    parser.add_argument(
        "--with",
        type=Path,
        dest="with_path",
        help="with --compare: compare it with this other result, without taking the exam",
    )
    parser.add_argument(
        "--yes", action="store_true", help="do not ask before calling the configured model"
    )


def main(args: argparse.Namespace) -> int:
    try:
        before = report.load(args.compare) if args.compare else None
        if args.with_path:
            if before is None:
                raise ValueError("--with needs --compare")
            print(report.compare(before, report.load(args.with_path)))
            return 0
        choose(args)
    except (ModelError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.model == "configured" and not args.yes and not _agreed(describe(args)):
        print("Nothing was asked.", file=sys.stderr)
        return 1
    command = [sys.executable, "-m", "syna.exam", "--model", args.model]
    for option, value in (
        ("--url", args.url),
        ("--chat-model", args.chat_model),
        ("--embedding-model", args.embedding_model),
        ("--repeat", args.repeat),
        ("--json", args.json_path and args.json_path.resolve()),
        ("--compare", args.compare and args.compare.resolve()),
    ):
        if value is not None:
            command += [option, str(value)]
    try:
        with _database() as url:
            return subprocess.run(
                command, env={**os.environ, "SYNA_DATABASE_URL": url}, check=False
            ).returncode
    except psycopg.Error as error:
        print(
            "error: The database of the exam could not be made: the user of SYNA_DATABASE_URL "
            f"must be allowed to create databases ({error})",
            file=sys.stderr,
        )
        return 1


def _agreed(question: str) -> bool:
    if not sys.stdin.isatty():
        print(f"{question} Add --yes to go on.", file=sys.stderr)
        return False
    return input(f"{question} Go on? [y/N] ").strip().lower() in ("y", "yes")


@contextmanager
def _database() -> Iterator[str]:
    """A new database next to the configured one, dropped at the end whatever happens."""
    configured = make_url(get_settings().database_url)
    name = f"{PREFIX}{uuid.uuid4().hex[:12]}"
    admin = configured.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield configured.set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
