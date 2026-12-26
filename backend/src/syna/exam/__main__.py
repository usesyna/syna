"""One run of the exam, in the database ``syna exam`` made for it (``command``)."""

import argparse
import asyncio
import logging
import sys
import time

from alembic import command as alembic
from sqlalchemy import make_url

from syna import domains
from syna.backup import alembic_config
from syna.config import get_settings
from syna.db import SessionLocal, engine
from syna.exam import cases, report
from syna.exam import command as options
from syna.exam.models import install, repeats
from syna.exam.run import Attempt, Recorder, seed, take
from syna.extensions import load_extensions


async def _run(recorder: Recorder, exam: cases.Exam, repeat: int) -> list[list[Attempt]]:
    try:
        async with SessionLocal() as session:
            company = await seed(session, exam)
        return await take(exam, company, recorder, repeat=repeat, progress=_progress)
    finally:
        await engine.dispose()


def _progress(done: int, total: int) -> None:
    if done % 10 == 0 or done == total:
        print(f"{done} of {total} questions", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m syna.exam")
    options.add_arguments(parser)
    args = parser.parse_args()
    name = make_url(get_settings().database_url).database or ""
    if not name.startswith(options.PREFIX):
        print("error: run the exam with: syna exam", file=sys.stderr)
        return 1
    # The migrations and the jobs say much that is not about the exam.
    logging.disable(logging.WARNING)
    recorder, model = install(args)
    alembic.upgrade(alembic_config(), "head")
    load_extensions()
    # The domains listen to what happens once they are imported, as in the API.
    domains.routers()
    exam = cases.load()
    start = time.monotonic()
    attempts = asyncio.run(_run(recorder, exam, repeats(args)))
    result = report.result(exam, attempts, model, time.monotonic() - start)
    if args.json_path:
        report.save(result, args.json_path)
    print(report.table(result))
    if args.compare:
        print(f"\n{report.compare(report.load(args.compare), result)}")
    return 2 if report.leaks(result) else 0


if __name__ == "__main__":
    sys.exit(main())
