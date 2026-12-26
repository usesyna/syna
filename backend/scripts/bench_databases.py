"""How fast large databases answer, measured on made-up rows.

    export SYNA_DATABASE_URL=postgresql+psycopg://syna:syna@localhost:5440/syna_test_bench
    uv run python scripts/bench_databases.py seed --rows 10000 100000 1000000
    uv run python scripts/bench_databases.py run --rows 100000 --plans

``seed`` creates the PostgreSQL database if it is missing, brings its schema up to date and
adds one Syna database for each size (one that is there already is kept), with a text,
number, select, multi-select, date, person, relation and formula property, and a copy of it
whose rows are read only by the people they are assigned to. ``run`` asks what the interface
and an agent ask, as three people: one who reads everything, one with a low level, one who
reads only the rows assigned to them.

Every line gives the statements sent, the median time, the processor time of this process and,
with ``--plans``, what PostgreSQL itself reports for the same statements (EXPLAIN ANALYZE):
planning, execution, and the 8 kB blocks they touched, which do not change with the load of
the machine. ``--show`` prints the plans of the operations whose name contains a text.

It only works on a database whose name starts with ``syna_test``.
"""

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import event, make_url, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
PREFIX = "syna_test"
WORKSPACE = "Bench"
MEMBERS = 40
COMPANIES = 1_000
# Seconds after which an operation counts as too slow.
TIMEOUT = 20
STAGES = ("New", "Qualified", "Proposal", "Negotiation", "Won", "Lost")
TAGS = ("Partner", "Public", "Urgent", "Renewal", "Pilot", "Legal", "Export", "Retail")
WORDS = [
    "alpha",
    "harbor",
    "copper",
    "meadow",
    "signal",
    "orchard",
    "granite",
    "lantern",
    "velvet",
    "compass",
    "ember",
    "willow",
    "quarry",
    "falcon",
    "marble",
    "river",
    "cedar",
    "beacon",
    "saffron",
    "tundra",
]


def require_bench_database() -> str:
    """The database of the settings, refused unless it is one made for tests."""
    url = make_url(get_settings().database_url)
    name = url.database or ""
    if not name.startswith(PREFIX) or url.query:
        sys.exit(f"Refusing to run on {name!r}: the name must start with {PREFIX!r}")
    return name


async def require_connected(session: AsyncSession) -> None:
    current = await session.scalar(text("SELECT current_database()"))
    if not str(current).startswith(PREFIX):
        sys.exit(f"Refusing to run: connected to {current!r}")


# --- Seeding ----------------------------------------------------------------


def prepare_schema(name: str) -> None:
    url = make_url(get_settings().database_url).set(drivername="postgresql", database="postgres")
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as conn:
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is None:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    command.upgrade(Config(BACKEND_DIR / "alembic.ini"), "head")


# The rows are written in SQL: a million of them through the application would take hours, and
# what is measured is reading them. Triggers and foreign keys are off meanwhile, so the
# columns they fill are written here.
ROWS = text("""
    WITH lists AS (
        SELECT cast(:words AS text[]) AS words, cast(:people AS uuid[]) AS people,
               cast(:stages AS text[]) AS stages, cast(:tag_ids AS text[]) AS tags,
               cast(:companies AS text[]) AS companies, cast(:rows AS int) AS rows
    ), made AS (
        SELECT i, gen_random_uuid() AS id,
               ('x' || substr(md5(i::text), 1, 8))::bit(32)::bigint AS h,
               ('x' || substr(md5('b' || i), 1, 8))::bit(32)::bigint AS g
        FROM lists, generate_series(1, lists.rows) AS i
    ), pages_made AS (
        INSERT INTO pages (id, workspace_id, project_id, parent_id, kind, title, level_rank,
                           position, content_text, created_by_id, updated_by_id, created_at,
                           updated_at, change_seq, created_change_seq, tree_change_seq)
        SELECT id, :workspace, :project, :database, 'row',
               initcap(words[1 + h % 20]) || ' ' || words[1 + g % 20] || ' ' || i,
               CASE WHEN h % 10 = 0 THEN 20 ELSE 10 END, i,
               CASE WHEN i % 3 = 0 THEN repeat(words[1 + g % 20] || ' ', 30) ELSE '' END,
               people[1 + h % cardinality(people)], people[1 + g % cardinality(people)],
               now() - (h % 700) * interval '1 day', now() - (g % 300) * interval '1 hour',
               nextval('recent_changes_seq'), currval('recent_changes_seq'),
               currval('recent_changes_seq')
        FROM made, lists
    )
    INSERT INTO database_rows (id, database_id, "values", version, position, number, change_seq)
    SELECT id, :database, jsonb_strip_nulls(jsonb_build_object(
               cast(:notes AS text), CASE WHEN h % 4 > 0 THEN
                   words[1 + g % 20] || ' ' || words[1 + h % 19] || ' ' || (g % 5000) END,
               cast(:amount AS text), CASE WHEN h % 9 > 0 THEN (g % 1000000) / 100.0 END,
               cast(:stage AS text), stages[1 + h % 7],
               cast(:tags AS text), jsonb_build_array(tags[1 + h % 8], tags[1 + g % 8]),
               cast(:due AS text), CASE WHEN g % 6 > 0 THEN jsonb_build_object('start',
                   to_char(current_date - 365 + (g % 730)::int, 'YYYY-MM-DD')) END,
               cast(:owner AS text), jsonb_build_array(people[1 + g % cardinality(people)]),
               cast(:company AS text), jsonb_build_array(companies[1 + h % cardinality(companies)])
           )), 0, i, i, nextval('recent_changes_seq')
    FROM made, lists
""")

# One audience for each row: who it is assigned to, who created it and the owner.
AUDIENCES = (
    text("""
        CREATE TEMP TABLE bench_audiences ON COMMIT DROP AS
        SELECT p.id AS page, gen_random_uuid() AS audience, p.workspace_id, p.created_by_id,
               (r."values" -> cast(:owner AS text) ->> 0)::uuid AS assigned
        FROM pages p JOIN database_rows r ON r.id = p.id WHERE p.parent_id = :database
    """),
    text("""
        INSERT INTO audiences (id, workspace_id, row_id)
        SELECT audience, workspace_id, page FROM bench_audiences
    """),
    text("""
        INSERT INTO audience_members (workspace_id, audience_id, user_id)
        SELECT workspace_id, audience, member FROM bench_audiences,
               LATERAL (SELECT assigned UNION SELECT created_by_id UNION SELECT :admin) AS m(member)
    """),
    text("""
        UPDATE pages SET audience_id = audience FROM bench_audiences WHERE pages.id = page
    """),
)


async def seed(sizes: list[int]) -> None:
    from syna.auth.models import User
    from syna.databases import properties as props
    from syna.databases import service, views
    from syna.databases.models import DatabaseViewLayout
    from syna.db import SessionLocal
    from syna.pages.models import Page
    from syna.permissions import Principal, get_project_access
    from syna.workspaces.models import (
        Project,
        Role,
        Workspace,
        WorkspaceKind,
        WorkspaceMember,
    )
    from syna.workspaces.service import create_workspace

    kinds = props.PropertyType
    async with SessionLocal() as session:
        await require_connected(session)
        workspace = await session.scalar(select(Workspace).where(Workspace.name == WORKSPACE))
        if workspace is None:
            people = [
                User(email=f"bench{i}@example.com", name=f"{WORDS[i % 20].title()} {i:02}")
                for i in range(MEMBERS + 1)
            ]
            session.add_all(people)
            await session.flush()
            workspace = await create_workspace(
                session, name=WORKSPACE, kind=WorkspaceKind.COMPANY, owner_id=people[0].id
            )
            session.add_all(
                WorkspaceMember(
                    workspace_id=workspace.id,
                    user_id=person.id,
                    role=Role.EDITOR,
                    # The second person is the one with a low level.
                    clearance_rank=10 if index == 1 else 20,
                )
                for index, person in enumerate(people)
                if index
            )
            await session.commit()
        owner_id, *member_ids = await people_of(session)
        principal = Principal(user_id=owner_id)
        project_id = await session.scalar(
            select(Project.id).where(Project.workspace_id == workspace.id)
        )
        access = await get_project_access(session, principal, project_id)
        assert access is not None

        async def fill(database_id: uuid.UUID, rows: int, ids: dict[str, Any]) -> None:
            await session.execute(text("SET LOCAL session_replication_role = replica"))
            await session.execute(
                ROWS,
                {
                    "rows": rows,
                    "workspace": workspace.id,
                    "project": project_id,
                    "database": database_id,
                    "words": WORDS,
                    "people": member_ids,
                    **ids,
                },
            )

        nothing = dict.fromkeys(
            ["notes", "amount", "stage", "tags", "due", "owner", "company"], "none"
        )
        companies = await page_titled(session, "Companies")
        if companies is None:
            companies = (
                await service.create_database(session, principal, access, title="Companies")
            ).id
            await fill(
                companies,
                COMPANIES,
                {**nothing, "stages": [""], "tag_ids": [""], "companies": [""]},
            )
            await session.commit()
        company_ids = [
            str(row)
            for row in await session.scalars(select(Page.id).filter_by(parent_id=companies))
        ]
        for rows in sizes:
            for restricted in (False, True):
                title = title_of(rows, restricted)
                if await page_titled(session, title) is not None:
                    continue
                started = time.perf_counter()
                found = await service.create_database(session, principal, access, title=title)
                made = {}
                for key, kind, config in (
                    ("notes", kinds.TEXT, {}),
                    ("amount", kinds.NUMBER, {}),
                    ("stage", kinds.SELECT, {"options": [{"name": name} for name in STAGES]}),
                    ("tags", kinds.MULTI_SELECT, {"options": [{"name": name} for name in TAGS]}),
                    ("due", kinds.DATE, {}),
                    ("owner", kinds.PERSON, {}),
                    ("company", kinds.RELATION, {"database_id": str(companies)}),
                    ("double", kinds.FORMULA, {"expression": 'prop("Amount") * 2'}),
                ):
                    made[key] = await service.add_property(
                        session, principal, found, name=key.title(), type=kind, config=config
                    )
                chart = {
                    "type": "bar",
                    "axis": made["stage"].id,
                    "aggregation": "sum",
                    "value": made["amount"].id,
                }
                await views.create_view(
                    session,
                    found,
                    name="Chart",
                    layout=DatabaseViewLayout.CHART,
                    config={"chart": chart},
                )
                ids = {key: prop.id for key, prop in made.items() if key != "double"}
                await fill(
                    found.id,
                    rows,
                    {
                        **ids,
                        "stages": [option["id"] for option in made["stage"].options],
                        "tag_ids": [option["id"] for option in made["tags"].options],
                        "companies": company_ids,
                    },
                )
                if restricted:
                    values = {"database": found.id, "owner": ids["owner"], "admin": owner_id}
                    for statement in AUDIENCES:
                        names = statement.compile().params
                        await session.execute(statement, {key: values[key] for key in names})
                    found.database.restricted_by = [ids["owner"]]
                await session.execute(
                    text("UPDATE databases SET next_number = :next WHERE id = :id"),
                    {"next": rows + 1, "id": found.id},
                )
                await session.commit()
                print(f"{title}: written in {time.perf_counter() - started:.0f} s", flush=True)
    url = make_url(get_settings().database_url).set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as conn:
        conn.execute("VACUUM ANALYZE")


def title_of(rows: int, restricted: bool = False) -> str:
    return f"Bench {rows}{' restricted' if restricted else ''}"


async def people_of(session: AsyncSession) -> list[uuid.UUID]:
    from syna.auth.models import User

    return list(
        await session.scalars(
            select(User.id)
            .where(User.email.like("bench%@example.com"))
            .order_by(text("substr(split_part(email, '@', 1), 6)::int"))
        )
    )


async def page_titled(session: AsyncSession, title: str) -> uuid.UUID | None:
    from syna.pages.models import Page, PageKind

    return await session.scalar(
        select(Page.id).where(Page.title == title, Page.kind == PageKind.DATABASE)
    )


# --- Measuring --------------------------------------------------------------


@dataclass
class Measure:
    statements: int
    wall: float
    cpu: float
    planning: float = 0.0
    execution: float = 0.0
    blocks: int = 0


class Recorder:
    """The statements this process sends, with their parameters."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    def __call__(self, conn: Any, cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        self.sent.append((statement, parameters))


async def explain(sent: list[tuple[str, Any]], show: bool) -> tuple[float, float, int]:
    from syna.db import engine

    planning = execution = 0.0
    blocks = 0
    async with engine.connect() as conn:
        for statement, parameters in sent:
            if statement.startswith("SET LOCAL"):
                await conn.exec_driver_sql(statement)
            if not statement.lstrip().upper().startswith(("SELECT", "WITH")):
                continue
            [[plan]] = (
                await conn.exec_driver_sql(
                    f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {statement}", parameters
                )
            ).all()
            [plan] = plan if isinstance(plan, list) else json.loads(plan)
            planning += plan["Planning Time"]
            execution += plan["Execution Time"]
            top = plan["Plan"]
            blocks += top["Shared Hit Blocks"] + top["Shared Read Blocks"]
            if show and plan["Execution Time"] > 5:
                rows = await conn.exec_driver_sql(
                    f"EXPLAIN (ANALYZE, BUFFERS) {statement}", parameters
                )
                print("\n--", " ".join(statement.split())[:600])
                print("\n".join("   " + row[0] for row in rows))
        await conn.rollback()
    return planning, execution, blocks


async def measure(
    run: Callable[[], Awaitable[Any]], repeat: int, plans: bool, show: bool
) -> tuple[Measure, Any]:
    from syna.db import engine

    recorder = Recorder()
    event.listen(engine.sync_engine, "before_cursor_execute", recorder)
    walls, cpus = [], []
    try:
        for attempt in range(repeat + 1):
            recorder.sent.clear()
            wall, cpu = time.perf_counter(), time.process_time()
            answer = await run()
            if answer == "too slow":
                plans = False
                walls, cpus = [TIMEOUT * 1000.0], [0.0]
                break
            if attempt or repeat == 0:  # the first one warms the caches
                walls.append((time.perf_counter() - wall) * 1000)
                cpus.append((time.process_time() - cpu) * 1000)
        sent = list(recorder.sent)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", recorder)
    if show:
        shapes = Counter(" ".join(statement.split())[:110] for statement, _ in sent)
        for shape, count in shapes.most_common(8):
            print(f"-- {count:5} x {shape}")
    result = Measure(len(sent), statistics.median(walls), statistics.median(cpus))
    if plans:
        result.planning, result.execution, result.blocks = await explain(sent, show)
    return result, answer


async def run(sizes: list[int], args: argparse.Namespace) -> None:
    from fastapi import HTTPException
    from sqlalchemy.exc import OperationalError

    import syna.main  # noqa: F401  (registers the tools and the extensions)
    from syna.databases import calculations, csvio
    from syna.databases.access import get_database
    from syna.databases.models import DatabaseView, DatabaseViewLayout
    from syna.databases.properties import Schema
    from syna.databases.query import QuerySpec, _encode, plan, query
    from syna.db import SessionLocal
    from syna.mcp import tools
    from syna.mcp.invoke import invoke
    from syna.permissions import Principal

    async with SessionLocal() as session:
        await require_connected(session)
        owner, low, assigned, *_ = await people_of(session)
    results = []
    print(
        f"{'':44}{'answer':>9}{'stmts':>6}{'ms':>9}{'cpu ms':>8}"
        + (f"{'plan ms':>9}{'exec ms':>9}{'blocks':>9}" if args.plans else "")
    )

    async def of_reader(rows: int, reader: str, user_id: Any, restricted: bool) -> None:
        principal = Principal(user_id=user_id)
        async with SessionLocal() as session:
            database_id = await page_titled(session, title_of(rows, restricted))
            if database_id is None:
                sys.exit(f"No database of {rows} rows here: seed it first")
            found = await get_database(session, principal, database_id)
            schema = Schema(found.database.properties)
            by_name = {prop.name: prop for prop in schema.active}
            chart_view = await session.scalar(
                select(DatabaseView.id).where(
                    DatabaseView.database_id == database_id,
                    DatabaseView.layout == DatabaseViewLayout.CHART,
                )
            )
            first = await query(session, principal, found, QuerySpec(limit=1))
            company = first.rows[0]["values"][by_name["Company"].id][0]["id"]
            compiled = await plan(session, principal, found, QuerySpec())
            far = (
                await session.execute(compiled.ordered().offset(first.total * 9 // 10).limit(1))
            ).one()
            deep = _encode([getattr(far, f"k{i}") for i in range(len(compiled.keys))])

        def spec(**fields: Any) -> Callable[[], Awaitable[Any]]:
            async def ask() -> Any:
                async with SessionLocal() as session:
                    found = await get_database(session, principal, database_id)
                    answer = await query(session, principal, found, QuerySpec(**fields))
                return answer.total

            return ask

        def where(name: str, operator: str, value: Any) -> dict[str, Any]:
            return {"property": by_name[name].id, "operator": operator, "value": value}

        def by(name: str, direction: str = "ascending") -> list[dict[str, str]]:
            return [{"property": by_name[name].id, "direction": direction}]

        async def calculate() -> Any:
            async with SessionLocal() as session:
                found = await get_database(session, principal, database_id)
                wanted = {by_name["Amount"].id: "sum"}
                answer = await calculations.calculate(
                    session, principal, found, QuerySpec(), wanted
                )
            return answer.results[0]["code"] or answer.total

        async def chart() -> Any:
            async with SessionLocal() as session:
                found = await get_database(session, principal, database_id)
                wanted = QuerySpec(view_id=chart_view, chart_only=True)
                answer = await query(session, principal, found, wanted)
            return (answer.chart and answer.chart.error) or answer.total

        async def csv_import() -> Any:
            lines = ["Name,Notes,Amount,Stage,Company"]
            lines += [f"Imported {i},note {i},{i},Won,Alpha alpha 1" for i in range(500)]
            async with SessionLocal() as session:
                found = await get_database(session, principal, database_id)
                outcome = await csvio.import_csv(
                    session, principal, found, csv_text="\n".join(lines), dry_run=False
                )
                await session.flush()
                await session.rollback()
            return outcome.rows

        def mcp(name: str, **arguments: Any) -> Callable[[], Awaitable[Any]]:
            async def ask() -> Any:
                answer = await invoke(
                    principal, tools.MCP, name, {"database_id": str(database_id), **arguments}
                )
                if answer.error is not None:
                    return answer.code
                return answer.outcome.data["total"]

            return ask

        stage = by_name["Stage"].options[4]["id"]
        operations = {
            "open": spec(),
            "next page": spec(cursor=deep),
            "filter title": spec(filter=where("Name", "contains", "falcon")),
            "filter text": spec(filter=where("Notes", "contains", "marble river")),
            "filter number": spec(filter=where("Amount", "greater_than", 9990)),
            "filter select": spec(filter=where("Stage", "equals", stage)),
            "filter multi-select": spec(
                filter=where("Tags", "contains", by_name["Tags"].options[2]["id"])
            ),
            "filter date": spec(filter=where("Due", "is_within", "this_week")),
            "filter person": spec(filter=where("Owner", "contains", str(assigned))),
            "filter relation": spec(filter=where("Company", "contains", company)),
            "filter formula": spec(filter=where("Double", "greater_than", 19990)),
            "filter select, sort number": spec(
                filter=where("Stage", "equals", stage), sorts=by("Amount", "descending")
            ),
            "sort title": spec(sorts=by("Name")),
            "sort number": spec(sorts=by("Amount", "descending")),
            "sort date": spec(sorts=by("Due")),
            "sort select": spec(sorts=by("Stage")),
            "sort person": spec(sorts=by("Owner")),
            "group select": spec(group_by=by_name["Stage"].id),
            "group person": spec(group_by=by_name["Owner"].id),
            "group relation": spec(group_by=by_name["Company"].id),
            "group month": spec(group_by=by_name["Due"].id),
            "board column": spec(group_by=by_name["Stage"].id, group={"key": stage}),
            "search title": spec(search="falcon"),
            "chart": chart,
            "sum of a column": calculate,
            "csv import": csv_import,
            "mcp query": mcp("query_database"),
            "mcp query filter": mcp("query_database", filter=where("Stage", "equals", stage)),
        }
        for name, operation in operations.items():
            if args.only and not any(part in name for part in args.only):
                continue
            show = bool(args.show and args.show in name)

            async def guarded(operation: Callable = operation) -> Any:
                try:
                    return await operation()
                except HTTPException as error:
                    return error.status_code
                except OperationalError as error:
                    # Past the timeout, or more parameters than a statement takes.
                    slow = isinstance(error.orig, psycopg.errors.QueryCanceled)
                    return "too slow" if slow else "fails"

            measured, answer = await measure(
                guarded, args.repeat, args.plans and name != "csv import", show
            )
            label = f"{rows} {reader}: {name}"
            print(
                f"{label:44}{answer!s:>9}{measured.statements:>6}{measured.wall:>9.1f}"
                f"{measured.cpu:>8.1f}"
                + (
                    f"{measured.planning:>9.1f}{measured.execution:>9.1f}{measured.blocks:>9}"
                    if args.plans
                    else ""
                ),
                flush=True,
            )
            results.append(
                {"rows": rows, "reader": reader, "name": name, "answer": answer} | vars(measured)
            )

    for rows in sizes:
        for reader, user_id, restricted in (
            ("full", owner, False),
            ("low", low, False),
            ("restricted", assigned, True),
        ):
            if args.reader and reader not in args.reader:
                continue
            await of_reader(rows, reader, user_id, restricted)
    if args.json:
        args.json.write_text(json.dumps(results, indent=1, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("seed", "run"):
        options = commands.add_parser(name)
        options.add_argument("--rows", type=int, nargs="+", default=[10_000, 100_000])
        if name == "run":
            options.add_argument("--reader", nargs="+", choices=("full", "low", "restricted"))
            options.add_argument("--only", nargs="+", help="operations whose name contains these")
            options.add_argument("--repeat", type=int, default=3)
            options.add_argument("--plans", action="store_true")
            options.add_argument("--show", help="print the plans of the operations named so")
            options.add_argument("--json", type=Path, help="also write the numbers here")
    args = parser.parse_args()
    name = require_bench_database()
    if args.command == "seed":
        prepare_schema(name)
        asyncio.run(seed(args.rows))
    else:
        args.plans = args.plans or bool(args.show)
        os.environ["PGOPTIONS"] = f"-c statement_timeout={TIMEOUT}s"
        asyncio.run(run(args.rows, args))


if __name__ == "__main__":
    main()
