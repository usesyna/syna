import asyncio
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from inspect import getsource
from io import StringIO

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from psycopg.errors import LockNotAvailable
from sqlalchemy import Connection, Engine, Select, event, func, inspect, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences.models import Audience
from syna.audit.models import AuditEvent
from syna.automations import triggers
from syna.automations.models import AutomationPageBlock, AutomationRule
from syna.databases.models import DatabaseRow
from syna.db import Base, engine
from syna.imports.models import Import, ImportAsset, ImportState
from syna.imports.plan import ImportFormat
from syna.memory.models import MemoryItem, MemoryKind
from syna.models import include_name
from syna.pages import mirror as page_mirror
from syna.pages.models import Page
from syna.workspaces.models import Project

from .agents_support import setup as agent_setup
from .automation_support import create_rule, install_model, only_defaults, run_due, waiting_jobs
from .conftest import BACKEND_DIR, Api, World, wait_for_waiters
from .database_support import add_property, create_database, create_row
from .mcp_support import connect, ok
from .messaging import create_channel, post
from .migration_support import (
    FORMS_REVISION,
    UNDO_CHANGE_SEQUENCES,
    historical_downgrade,
    run_migration,
)
from .search_support import note
from .test_pages import create as new_page
from .test_pages import write as write_page
from .test_sharing import allow, page, publish
from .test_whiteboards import create as create_whiteboard

DEPENDENCY_REVISION = "b14988f9832e"
DEPENDENCY_PARENT = "293f75cd8af6"
PUBLIC_SITES = "6ef935ec145b"
REMINDERS_REVISION = "a820fa6e3101"
REMINDERS_PARENT = "73a8da5c18b4"
REDEEMED_UPLOAD_LINKS_PARENT = "d8e68ce4ff2d"
IMPORT_FLOOR_PARENT = "1a5bfc9c6416"
PURGED_TARGETS_PARENT = "1a02958a6c46"
PAGE_CONTRIBUTORS_PARENT = "7c3e5a91d204"


def head_revision() -> str:
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini")).get_current_head()
    assert head is not None
    return head


BEFORE_ROW_AUTOMATIONS = "0232a25af531"
ROW_AUTOMATIONS = "9bb0b37eac17"
UNDO_CHECKPOINTS = "c1c97a7badb0"
BOARD_HISTORY = "0f0448e71723"

INSERT_SITE = text("""
    INSERT INTO public_sites (
        project_id, slug, title, theme, level_rank, excluded_ids, published_at
    )
    VALUES (:project, :slug, 'Handbook', 'light', 0, '[]', now())
""")
RENAME_SITE = text("UPDATE public_sites SET slug = 'new-handbook' WHERE slug = 'handbook'")


@pytest.mark.parametrize("pending", [False, True], ids=["empty", "pending"])
async def test_reminder_migration_downgrade(world: World, db: AsyncSession, pending: bool) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    if pending:
        channel = await create_channel(world.owner, world.general, "reminders", level_rank=0)
        message = await post(world.owner, channel, "Remember this")
        await db.execute(
            text("""
                INSERT INTO message_reminders (user_id, message_id, due_at)
                VALUES (:user_id, :message_id, now() + interval '1 hour')
                """),
            {"user_id": world.owner.id, "message_id": message["id"]},
        )
        await db.commit()

    try:
        if pending:
            with pytest.raises(DBAPIError, match="Deliver or cancel all pending message reminders"):
                await asyncio.to_thread(command.downgrade, config, REMINDERS_PARENT)
            async with engine.connect() as connection:
                # A refused downgrade rolls back whole: the database stays at its head.
                assert await connection.scalar(
                    text("SELECT version_num FROM alembic_version")
                ) == await asyncio.to_thread(head_revision)
                assert await connection.scalar(text("SELECT count(*) FROM message_reminders")) == 1
        else:
            await asyncio.to_thread(command.downgrade, config, REMINDERS_PARENT)
            async with engine.connect() as connection:
                assert (
                    await connection.scalar(text("SELECT version_num FROM alembic_version"))
                    == REMINDERS_PARENT
                )
                assert (
                    await connection.scalar(text("SELECT to_regclass('message_reminders')")) is None
                )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


@pytest.mark.parametrize("claims", ["empty", "expired", "pending"])
async def test_redeemed_upload_links_migration_downgrade(db: AsyncSession, claims: str) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    if claims != "empty":
        await db.execute(
            text("""
                INSERT INTO redeemed_upload_links (expires_at)
                VALUES (now() + :minutes * interval '1 minute')
            """),
            {"minutes": 15 if claims == "pending" else -1},
        )
        await db.commit()

    try:
        if claims == "pending":
            with pytest.raises(DBAPIError, match="Wait for redeemed upload links to expire"):
                await asyncio.to_thread(command.downgrade, config, REDEEMED_UPLOAD_LINKS_PARENT)
            assert (
                await db.scalar(text("SELECT version_num FROM alembic_version")) == head_revision()
            )
            assert await db.scalar(text("SELECT count(*) FROM redeemed_upload_links")) == 1
        else:
            await asyncio.to_thread(command.downgrade, config, REDEEMED_UPLOAD_LINKS_PARENT)
            assert (
                await db.scalar(text("SELECT version_num FROM alembic_version"))
                == REDEEMED_UPLOAD_LINKS_PARENT
            )
            assert await db.scalar(text("SELECT to_regclass('redeemed_upload_links')")) is None
            # Only this revision is undone: the one before it keeps its table.
            assert await db.scalar(text("SELECT to_regclass('mcp_idempotency_keys')")) is not None
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")


@pytest.mark.parametrize("floor", ["rebuilt", "lost"])
async def test_import_floor_migration_downgrade(world: World, db: AsyncSession, floor: str) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    page = await new_page(world.owner, world.general, "Imported", level_rank=0)
    attachment = await world.owner.client.post(
        f"/projects/{world.general}/attachments",
        data={"level_rank": "20"},
        files={"file": ("notes.txt", b"Imported notes")},
    )
    assert attachment.is_success, attachment.text
    run = Import(
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(world.general),
        format=ImportFormat.NOTION,
        file_name="export.zip",
        size_bytes=1,
        sha256="0" * 64,
        level_rank=0,
        state=ImportState.DONE,
        analysis={},
    )
    db.add(run)
    await db.flush()
    db.add(
        ImportAsset(
            import_id=run.id,
            workspace_id=run.workspace_id,
            page_id=uuid.UUID(page["id"]),
            attachment_id=uuid.UUID(attachment.json()["id"]),
            level_floor=20,
        )
    )
    if floor == "lost":
        # The page rose to its file: the upgrade would not find the floor again.
        await db.execute(update(Page).where(Page.id == uuid.UUID(page["id"])).values(level_rank=20))
    await db.commit()

    try:
        if floor == "lost":
            with pytest.raises(DBAPIError, match="keep level floors this downgrade would lose"):
                await asyncio.to_thread(command.downgrade, config, IMPORT_FLOOR_PARENT)
            assert (
                await db.scalar(text("SELECT version_num FROM alembic_version")) == head_revision()
            )
        else:
            await asyncio.to_thread(command.downgrade, config, IMPORT_FLOOR_PARENT)
            assert (
                await db.scalar(text("SELECT version_num FROM alembic_version"))
                == IMPORT_FLOOR_PARENT
            )
            await asyncio.to_thread(command.upgrade, config, "head")
            assert await db.scalar(text("SELECT level_floor FROM import_assets")) == 20
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_import_floor_migration_downgrade_does_not_wait_for_imported_files() -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    async with engine.connect() as holder:
        await holder.execute(text("LOCK TABLE import_assets IN ROW SHARE MODE"))
        try:
            with pytest.raises(DBAPIError, match="could not obtain lock"):
                await asyncio.to_thread(command.downgrade, config, IMPORT_FLOOR_PARENT)
        finally:
            await holder.rollback()
    await asyncio.to_thread(command.upgrade, config, "head")
    async with engine.connect() as connection:
        assert await connection.scalar(
            text("SELECT version_num FROM alembic_version")
        ) == await asyncio.to_thread(head_revision)


async def test_first_site_migration_reserves_addresses_before_upgrade(
    world: World, db: AsyncSession
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(command.downgrade, config, PUBLIC_SITES)
    try:
        await db.execute(INSERT_SITE, {"project": world.general, "slug": "handbook"})
        await db.execute(RENAME_SITE)
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    with pytest.raises(IntegrityError, match="This site address is already in use"):
        await db.execute(INSERT_SITE, {"project": world.other_general, "slug": "handbook"})
    await db.rollback()


async def test_site_migration_upgrades_legacy_first_revision(
    world: World, db: AsyncSession
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(command.downgrade, config, PUBLIC_SITES)
    try:
        # Reproduce the schema originally shipped under this revision ID.
        await db.execute(text("DROP TRIGGER public_site_reserve_slug ON public_sites"))
        await db.execute(text("DROP FUNCTION reserve_public_site_slug()"))
        await db.execute(text("DROP TABLE site_slug_reservations"))
        await db.execute(INSERT_SITE, {"project": world.general, "slug": "handbook"})
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    await db.execute(RENAME_SITE)
    for slug in ("handbook", "new-handbook"):
        with pytest.raises(IntegrityError, match="This site address is already in use"):
            async with db.begin_nested():
                await db.execute(INSERT_SITE, {"project": world.other_general, "slug": slug})
    await db.rollback()


async def test_site_migration_downgrade_preserves_old_addresses(
    world: World, db: AsyncSession
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await db.execute(INSERT_SITE, {"project": world.general, "slug": "handbook"})
    await db.execute(RENAME_SITE)
    await db.commit()
    try:
        await asyncio.to_thread(command.downgrade, config, PUBLIC_SITES)
        reservations = await db.scalars(text("SELECT slug FROM site_slug_reservations"))
        assert set(reservations.all()) == {"handbook", "new-handbook"}
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    with pytest.raises(IntegrityError, match="This site address is already in use"):
        await db.execute(INSERT_SITE, {"project": world.other_general, "slug": "handbook"})
    await db.rollback()


@contextmanager
def _track_dependency_view_attempts() -> Iterator[asyncio.Queue[None]]:
    loop = asyncio.get_running_loop()
    attempts: asyncio.Queue[None] = asyncio.Queue()

    def record_attempt(_connection, _cursor, statement, *_):
        if statement.lstrip().startswith("CREATE OR REPLACE VIEW block_input_dependencies"):
            loop.call_soon_threadsafe(attempts.put_nowait, None)

    event.listen(Engine, "before_cursor_execute", record_attempt)
    try:
        yield attempts
    finally:
        event.remove(Engine, "before_cursor_execute", record_attempt)


def _diff(connection: Connection) -> list:
    context = MigrationContext.configure(connection, opts={"include_name": include_name})
    return compare_metadata(context, Base.metadata)


async def test_migrations_match_the_models() -> None:
    async with engine.connect() as connection:
        assert await connection.run_sync(_diff) == []


# Added by revisions after the data migrations that run application code.
LATER_COLUMNS = {
    ("automation_rules", "envelope"),
    ("automation_rules", "definition_revision"),
    ("pages", "updated_level_rank"),
}


def _upgrade_on_an_older_schema(
    connection: Connection,
    revision: str,
    added_by_revision: Sequence[str],
    query: Select,
    lent: set[tuple[str, str]],
) -> tuple:
    # Before the later revisions, as on an installation upgrading from then.
    for table, column in sorted(LATER_COLUMNS):
        connection.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
    connection.execute(text("DROP TABLE page_contributors"))
    for statement in added_by_revision:
        connection.execute(text(statement))
    script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))
    context = MigrationContext.configure(connection)
    with Operations.context(context), context.begin_transaction():
        script.get_revision(revision).module.upgrade()
    columns = {
        (table, column["name"])
        for table in {table for table, _ in lent}
        for column in inspect(connection).get_columns(table)
    }
    tables = set(inspect(connection).get_table_names())
    return connection.scalar(query), columns, tables


async def _upgrade_in_a_rolled_back_transaction(
    revision: str,
    query: Select,
    added_by_revision: Sequence[str] = (),
    lent: set[tuple[str, str]] = frozenset(),
) -> object:
    lent = LATER_COLUMNS | lent
    async with engine.connect() as connection, connection.begin() as transaction:
        result, columns, tables = await connection.run_sync(
            _upgrade_on_an_older_schema, revision, added_by_revision, query, lent
        )
        await transaction.rollback()
    # The schema lent to the models leaves with the data step.
    assert not lent & columns
    assert "page_contributors" not in tables
    return result


async def _block_reading_a_raised_note(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> Select:
    install_model(monkeypatch)
    await only_defaults(world.acme)
    risks = await new_page(world.owner, world.general, "Risks")
    raised = await note(db, world.owner, world.general, "Supplier", "vendor risk: supplier")
    block = await world.owner.client.post(
        f"/pages/{risks['id']}/living-blocks",
        json={"instruction": "vendor risk", "trigger": {"type": "manual"}},
    )
    assert block.status_code == 201, block.text
    await run_due()
    # Raised without the event that blanks the block at once: the recovery finds it.
    await db.execute(update(MemoryItem).where(MemoryItem.id == raised.id).values(level_rank=20))
    await db.commit()
    return select(AutomationPageBlock.state).where(
        AutomationPageBlock.page_id == uuid.UUID(risks["id"])
    )


async def test_generated_content_recovery_runs_on_a_schema_from_before_later_columns(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = await _block_reading_a_raised_note(world, db, monkeypatch)
    assert await _upgrade_in_a_rolled_back_transaction("547263946591", state) == "pending"


async def test_trash_recheck_runs_on_a_schema_from_before_later_columns(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = await _block_reading_a_raised_note(world, db, monkeypatch)
    trashed = await api.create_project(world.owner, world.acme, "Old plans")
    await db.execute(
        update(Project).where(Project.id == uuid.UUID(trashed["id"])).values(trashed_at=func.now())
    )
    await db.commit()
    blanked = await _upgrade_in_a_rolled_back_transaction(
        "ee6734709538",
        state,
        [
            "ALTER TABLE automation_page_blocks DROP COLUMN suspended_content",
            "ALTER TABLE projects DROP COLUMN trash_replacement_id",
        ],
    )
    assert blanked == "pending"


async def test_saved_answer_sources_close_on_a_schema_from_before_later_columns(
    world: World, db: AsyncSession
) -> None:
    saved = await new_page(world.owner, world.general, "Saved answer")
    await write_page(world.owner, saved, "The answer as saved.")
    assert await page_mirror.sync_page(db, uuid.UUID(saved["id"]))
    # A write whose proposal is gone leaves no reliable audience for the saved text.
    db.add(
        AuditEvent(
            workspace_id=uuid.UUID(world.acme),
            action="assistant.write",
            target_type="page",
            target_id=saved["id"],
            outcome="success",
            details={"tool": "create_page", "proposal_id": str(uuid.uuid4())},
        )
    )
    await db.commit()
    page_id = uuid.UUID(saved["id"])
    closed_mirror = (
        select(func.count())
        .select_from(MemoryItem)
        .join(Page, Page.audience_id == MemoryItem.audience_id)
        .join(Audience, Audience.id == Page.audience_id)
        .where(
            Page.id == page_id,
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.external_id == str(page_id),
            Audience.closed_at.is_not(None),
        )
    )
    closed = await _upgrade_in_a_rolled_back_transaction(
        "0973cd0667c4",
        closed_mirror,
        [
            # The undo trigger of a later revision watches the column.
            "DROP TRIGGER stamp_undo_update ON pages",
            "ALTER TABLE pages DROP COLUMN source_ids",
            # Closing the page also closes its memory mirror.
            "ALTER TABLE memory_items DROP COLUMN stale_since",
            # The mirror reads the tenancy of its inputs through views a later revision adds.
            "DROP VIEW block_input_dependencies",
            "DROP VIEW memory_input_dependencies",
        ],
        {("memory_items", "stale_since")},
    )
    # The page and its memory mirror share an audience nobody can join any more.
    assert closed == 1


async def test_row_automation_upgrade_scrubs_legacy_pause_reasons(world, db):
    config = Config(BACKEND_DIR / "alembic.ini")
    workspace = uuid.UUID(world.acme)
    failures = AutomationRule(
        workspace_id=workspace,
        name="Summarise notes",
        trigger={"type": "memory_item"},
        action={"type": "summarise"},
        pause_code="repeated_failures",
        pause_reason=(
            "Paused after 2 failed runs. Last error: The model provider failed: private text"
        ),
    )
    owner = AutomationRule(
        workspace_id=workspace,
        name="Refresh a page",
        trigger={"type": "page"},
        action={"type": "summarise"},
        pause_code="owner_lost_access",
        pause_reason="The rule owner no longer has access.",
    )
    db.add_all([failures, owner])
    await db.commit()

    try:
        await asyncio.to_thread(command.downgrade, config, BEFORE_ROW_AUTOMATIONS)
        await asyncio.to_thread(command.upgrade, config, ROW_AUTOMATIONS)
        reasons = dict(
            (
                await db.execute(
                    select(AutomationRule.id, AutomationRule.pause_reason).where(
                        AutomationRule.id.in_([failures.id, owner.id])
                    )
                )
            ).all()
        )
        assert reasons == {
            failures.id: "Paused after repeated failures.",
            owner.id: owner.pause_reason,
        }
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_the_purged_targets_upgrade_remembers_what_pages_still_refer_to(world, db):
    from syna.pages.models import PageReference, PurgedTarget, ReferenceTarget

    config = Config(BACKEND_DIR / "alembic.ini")
    low = await new_page(world.owner, world.general, "Low", level_rank=0)
    high = await new_page(world.owner, world.general, "High", level_rank=20)
    live = await new_page(world.owner, world.general, "Live")
    purged = uuid.uuid4()
    for host in (low, high):
        db.add(
            PageReference(
                page_id=uuid.UUID(host["id"]),
                target_type=ReferenceTarget.MEMORY_ITEM,
                target_id=purged,
            )
        )
    db.add(
        PageReference(
            page_id=uuid.UUID(low["id"]),
            target_type=ReferenceTarget.PAGE,
            target_id=uuid.UUID(live["id"]),
        )
    )
    await db.commit()

    try:
        await asyncio.to_thread(command.downgrade, config, PURGED_TARGETS_PARENT)
        await asyncio.to_thread(command.upgrade, config, "head")
        kept = (await db.execute(select(PurgedTarget))).scalars().all()
        # As confidential as the most confidential page that refers to it; what exists is no
        # purged target.
        assert [(row.id, row.project_id, row.level_rank) for row in kept] == [
            (purged, uuid.UUID(world.general), 20)
        ]
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_the_page_contributors_upgrade_keeps_the_authors_of_the_checkpoints(world, db):
    from syna.pages.models import PageContributor, PageRevision, PageRevisionKind

    config = Config(BACKEND_DIR / "alembic.ini")
    page = await new_page(world.owner, world.general, "Kept")
    for level_rank, author in ((20, world.editor.id), (10, world.editor.id), (20, None)):
        db.add(
            PageRevision(
                page_id=uuid.UUID(page["id"]),
                kind=PageRevisionKind.AUTO,
                title="Kept",
                state=b"",
                page_version=0,
                level_rank=level_rank,
                content_author_id=author,
            )
        )
    await db.commit()

    try:
        await asyncio.to_thread(command.downgrade, config, PAGE_CONTRIBUTORS_PARENT)
        await asyncio.to_thread(command.upgrade, config, "head")
        kept = await db.scalars(
            select(PageContributor).where(PageContributor.user_id == world.editor.id)
        )
        # At the lowest level a checkpoint kept them at.
        assert [(row.page_id, row.user_id, row.level_rank) for row in kept] == [
            (uuid.UUID(page["id"]), world.editor.id, 10)
        ]
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_the_page_contributors_upgrade_keeps_the_authors_of_the_pages(
    api: Api, world: World, db: AsyncSession
) -> None:
    """Who last wrote in a page, with no checkpoint of it, stays one who wrote in it once
    someone else saves."""
    from syna.pages.models import PageRevision

    config = Config(BACKEND_DIR / "alembic.ini")
    page = await new_page(world.owner, world.general, "Last written by the editor")
    await write_page(world.editor, page, "A line of the editor.")
    try:
        await asyncio.to_thread(command.downgrade, config, PAGE_CONTRIBUTORS_PARENT)
        await db.execute(
            PageRevision.__table__.delete().where(PageRevision.page_id == uuid.UUID(page["id"]))
        )
        await db.commit()
        await asyncio.to_thread(command.upgrade, config, "head")
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")
    await write_page(world.owner, page, "A later line of the owner.")

    _, token = await api.token(world.editor, read_only=True)
    async with connect(token["token"]) as client:
        result = await ok(client, "list_my_pages")
        assert [found["title"] for found in result.data["pages"]] == ["Last written by the editor"]


async def test_row_automation_rollback_leaves_previous_scheduler_runnable(world, db):
    await only_defaults(world.acme)
    database = await create_database(world.owner, world.general)
    due = (await add_property(world.owner, database, "Due", "date"))["id"]
    modern = await create_rule(
        world.owner,
        world.acme,
        name="Duplicate overdue rows",
        project_id=world.general,
        trigger={"type": "date_reached", "property": due},
        action={
            "type": "database_action",
            "operation": "steps",
            "database_id": database["id"],
            "steps": [{"type": "duplicate_row"}],
        },
    )
    legacy = await create_rule(
        world.owner,
        world.acme,
        name="Create meeting tasks each hour",
        project_id=world.general,
        trigger={"type": "schedule", "every": "interval", "interval_minutes": 60},
        action={
            "type": "database_action",
            "operation": "create_tasks_from_actions",
            "database_id": database["id"],
        },
    )
    workspace = uuid.UUID(world.acme)
    mark_due = text("""
        UPDATE automation_rules SET next_run_at = now() - interval '1 minute'
        WHERE enabled AND workspace_id = :workspace
    """)
    await db.execute(mark_due, {"workspace": workspace})
    assert await triggers.enqueue_due(db, workspace_id=workspace) == 2
    await db.execute(mark_due, {"workspace": workspace})
    await db.commit()

    config = Config(BACKEND_DIR / "alembic.ini")
    script = ScriptDirectory.from_config(config)
    assert any(
        revision.revision == BOARD_HISTORY
        for revision in script.iterate_revisions("head", ROW_AUTOMATIONS)
    )
    assert script.get_revision(BOARD_HISTORY).down_revision == UNDO_CHECKPOINTS
    assert script.get_revision(UNDO_CHECKPOINTS).down_revision == UNDO_CHANGE_SEQUENCES
    assert script.get_revision(UNDO_CHANGE_SEQUENCES).down_revision == ROW_AUTOMATIONS
    assert script.get_revision(ROW_AUTOMATIONS).down_revision == BEFORE_ROW_AUTOMATIONS
    try:
        await asyncio.to_thread(command.downgrade, config, ROW_AUTOMATIONS)
        await asyncio.to_thread(command.downgrade, config, "-1")
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == (
            BEFORE_ROW_AUTOMATIONS
        )
        due_rules = await db.execute(
            text("""
                SELECT id, action FROM automation_rules
                WHERE workspace_id = :workspace AND enabled
                      AND paused_at IS NULL AND next_run_at <= now()
            """),
            {"workspace": workspace},
        )
        [(rule_id, action)] = due_rules.all()
        assert str(rule_id) == legacy["id"]
        assert "steps" not in action
        assert "filter" not in action
        assert (
            await db.scalar(
                text("SELECT id FROM automation_rules WHERE id = :id"), {"id": modern["id"]}
            )
            is None
        )
        for relation in (
            "automation_row_changes",
            "automation_row_deadlines",
            "ix_pages_deadline_scan",
        ):
            assert (
                await db.scalar(text("SELECT to_regclass(:relation)"), {"relation": relation})
                is None
            )
        columns = await db.scalars(
            text("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name IN ('automation_rules', 'automation_runs')
                  AND (column_name = 'definition_revision' OR column_name LIKE 'deadline_%')
            """)
        )
        assert columns.all() == []
        jobs = await waiting_jobs()
        assert {job["args"]["rule_id"] for job in jobs} == {modern["id"], legacy["id"]}
        assert all("revision" not in job["args"] for job in jobs)
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    async with engine.connect() as connection:
        assert await connection.run_sync(_diff) == []


@pytest.mark.parametrize("downgrade", [False, True], ids=["upgrade", "downgrade"])
@pytest.mark.parametrize("table_first", [False, True], ids=["view-first", "table-first"])
async def test_dependency_migration_during_living_block_write(
    world: World, db: AsyncSession, downgrade: bool, table_first: bool
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    page_id = uuid.UUID((await page(world.owner, world.general))["id"])
    workspace_id = uuid.UUID(world.acme)
    rule = AutomationRule(workspace_id=workspace_id, name="Living block", trigger={}, action={})
    db.add(rule)
    await db.flush()
    input_id = uuid.uuid4()
    db.add(
        AutomationPageBlock(
            workspace_id=workspace_id, rule_id=rule.id, page_id=page_id, input_ids=[input_id]
        )
    )
    await db.commit()

    read_view = text("SELECT input_id FROM block_input_dependencies WHERE page_id = :page_id")
    lock_binding = (
        select(AutomationPageBlock.id)
        .where(AutomationPageBlock.page_id == page_id)
        .with_for_update()
    )
    migrate, target = (
        (command.downgrade, DEPENDENCY_PARENT)
        if downgrade
        else (command.upgrade, DEPENDENCY_REVISION)
    )
    new_input_id = uuid.uuid4()
    try:
        source = DEPENDENCY_REVISION if downgrade else DEPENDENCY_PARENT
        await asyncio.to_thread(historical_downgrade, config, source)

        async with engine.connect() as worker:
            await worker.execute(text("SET LOCAL statement_timeout = '5s'"))
            await worker.execute(text("SET LOCAL deadlock_timeout = '100ms'"))
            if table_first:
                assert await worker.scalar(lock_binding) is not None
            assert await worker.scalar(read_view, {"page_id": page_id}) == input_id

            migration = asyncio.create_task(asyncio.to_thread(migrate, config, target))
            try:
                await wait_for_waiters(1)
                result = await worker.execute(
                    update(AutomationPageBlock)
                    .where(AutomationPageBlock.page_id == page_id)
                    .values(input_ids=[new_input_id])
                )
                assert result.rowcount == 1
                await worker.commit()
            finally:
                await worker.rollback()
                await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == target
            )
            assert await connection.scalar(read_view, {"page_id": page_id}) == new_input_id
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_dependency_upgrade_retries_view_lock_timeout() -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(historical_downgrade, config, DEPENDENCY_PARENT)

    try:
        async with engine.connect() as reader:
            await reader.execute(text("SELECT 1 FROM block_input_dependencies LIMIT 0"))
            with _track_dependency_view_attempts() as attempts:
                migration = asyncio.create_task(
                    asyncio.to_thread(command.upgrade, config, DEPENDENCY_REVISION)
                )
                try:
                    await asyncio.wait_for(attempts.get(), timeout=5)
                    await asyncio.wait_for(attempts.get(), timeout=5)
                finally:
                    await reader.rollback()
                    await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == DEPENDENCY_REVISION
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_dependency_upgrade_attempts_view_lock_once_after_an_earlier_revision() -> None:
    older_revision = "4da178fc5270"
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(historical_downgrade, config, older_revision)

    try:
        async with engine.connect() as reader:
            await reader.execute(text("SELECT 1 FROM block_input_dependencies LIMIT 0"))
            with _track_dependency_view_attempts() as attempts:
                migration = asyncio.create_task(
                    asyncio.to_thread(command.upgrade, config, DEPENDENCY_REVISION)
                )
                try:
                    with pytest.raises(DBAPIError) as error:
                        await asyncio.wait_for(asyncio.shield(migration), timeout=5)
                    assert isinstance(error.value.orig, LockNotAvailable)
                    assert attempts.qsize() == 1
                finally:
                    await reader.rollback()
                    if not migration.done():
                        await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == older_revision
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_dependency_upgrade_times_out_on_locked_version_stamp() -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(historical_downgrade, config, DEPENDENCY_PARENT)

    try:
        async with engine.connect() as blocker:
            assert (
                await blocker.scalar(text("SELECT version_num FROM alembic_version FOR UPDATE"))
                == DEPENDENCY_PARENT
            )
            migration = asyncio.create_task(
                asyncio.to_thread(command.upgrade, config, DEPENDENCY_REVISION)
            )
            try:
                with pytest.raises(DBAPIError) as error:
                    await asyncio.wait_for(asyncio.shield(migration), timeout=5)
                assert isinstance(error.value.orig, LockNotAvailable)
                assert "UPDATE alembic_version" in (error.value.statement or "")
            finally:
                await blocker.rollback()
                if not migration.done():
                    await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == DEPENDENCY_PARENT
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


@pytest.mark.parametrize("downgrade", [False, True], ids=["upgrade", "downgrade"])
def test_dependency_migration_offline_sql_is_atomic(downgrade: bool) -> None:
    source, target = (
        (DEPENDENCY_REVISION, DEPENDENCY_PARENT)
        if downgrade
        else (DEPENDENCY_PARENT, DEPENDENCY_REVISION)
    )
    output = StringIO()
    config = Config(BACKEND_DIR / "alembic.ini", output_buffer=output)
    migrate = command.downgrade if downgrade else command.upgrade
    migrate(config, f"{source}:{target}", sql=True)

    sql = output.getvalue().strip()
    lines = sql.splitlines()
    assert lines.count("BEGIN;") == lines.count("COMMIT;") == 1
    assert sql.startswith("BEGIN;")
    assert sql.endswith("COMMIT;")
    timeout = sql.index("SET LOCAL lock_timeout = '500ms';")
    function = sql.index("CREATE OR REPLACE FUNCTION memory_inputs_of")
    view = sql.index("CREATE OR REPLACE VIEW block_input_dependencies")
    stamp = sql.index(f"UPDATE alembic_version SET version_num='{target}'")
    assert timeout < function < view < stamp
    assert "SAVEPOINT" not in sql
    assert "CREATE INDEX" not in sql
    assert "DROP INDEX" not in sql
    assert sql.count("lock_timeout") == 1


@pytest.mark.parametrize("going", ["upgrade", "downgrade"])
def test_a_migration_does_not_make_everyone_wait_behind_a_lock(going: str) -> None:
    """From the reading of scans on: each gives up at once on a table in use."""
    script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))
    for revision in script.iterate_revisions("heads", "e94a1c7d2f60"):
        source = getsource(getattr(revision.module, going))
        assert "SET LOCAL lock_timeout" in source, revision.revision


def test_routing_downgrade_offline_sql_refuses_before_dropping_anything() -> None:
    output = StringIO()
    config = Config(BACKEND_DIR / "alembic.ini", output_buffer=output)
    command.downgrade(config, "979d4db19ff1:7c2e19b4d05a", sql=True)

    sql = output.getvalue()
    guard = sql.index("Remove instance connections, routing rules and routed items first")
    assert sql.index("LOCK TABLE connections") < guard
    assert "connection_routed_items IN SHARE ROW EXCLUSIVE MODE" in sql
    assert guard < sql.index("DROP TABLE connection_routed_items")


@pytest.mark.parametrize("kind", ["project", "workspace"])
async def test_tenancy_downgrade_requires_resolving_trash(world: World, kind: str) -> None:
    await allow(world)
    document = await page(world.owner, world.general, "Public handbook", level_rank=0)
    await publish(world.owner, document["id"])
    target = world.general if kind == "project" else world.acme
    path = f"/trash/{kind}/{target}"
    moved = await world.owner.client.post(
        path, json={"name": "General" if kind == "project" else "Acme"}
    )
    assert moved.status_code == 200, moved.text

    script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))
    revision = script.get_revision("ee6734709538")
    assert revision is not None

    def downgrade(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()

    async with engine.connect() as connection:
        with pytest.raises(DBAPIError, match="Restore or purge all workspace and project trash"):
            await connection.run_sync(downgrade)
        await connection.rollback()

    assert (await world.owner.client.post(f"{path}/restore")).status_code == 204
    async with engine.connect() as connection:
        await connection.run_sync(downgrade)
        await connection.rollback()


async def test_forms_migration_downgrades_without_losing_ordinary_rows(world: World) -> None:
    database = await create_database(world.owner, world.general)
    row = await create_row(world.owner, database, "Ordinary row")
    config = Config(BACKEND_DIR / "alembic.ini")
    previous = "3469ccbc93da"
    try:
        await asyncio.to_thread(command.downgrade, config, previous)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == previous
            )
            assert await connection.scalar(text("SELECT to_regclass('database_forms')")) is None
            assert not await connection.scalar(
                text("""
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = 'database_rows'
                        AND column_name = 'public_form_submission'
                    )
                    """)
            )
            assert (
                await connection.scalar(
                    text("SELECT id::text FROM database_rows WHERE id::text = :id"),
                    {"id": row["id"]},
                )
                == row["id"]
            )
            with pytest.raises(DBAPIError, match="ck_database_views_layout"):
                await connection.execute(text("UPDATE database_views SET layout = 'form'"))
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_page_view_downgrade_leaves_only_the_views_of_databases(world: World) -> None:
    from .test_database_block_views import block_view
    from .test_whiteboards_embedding import page as new_host

    host = await new_host(world.editor, world.general, "Host", level_rank=0)
    database = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    own = await block_view(world.editor, database, host["id"])
    config = Config(BACKEND_DIR / "alembic.ini")
    previous = ScriptDirectory.from_config(config).get_revision("7c2e19b4d05a").down_revision
    try:
        await asyncio.to_thread(command.downgrade, config, previous)
        async with engine.connect() as connection:
            left = await connection.scalars(
                text("SELECT id::text FROM database_views WHERE database_id = :id"),
                {"id": database["id"]},
            )
            assert left.all() == [database["views"][0]["id"]]
            assert own["id"] != database["views"][0]["id"]
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_page_view_downgrade_waits_for_a_view_of_a_page_being_added(world: World) -> None:
    from .test_database_block_views import block_view
    from .test_whiteboards_embedding import page as new_host

    host = await new_host(world.editor, world.general, "Host", level_rank=0)
    database = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    own = await block_view(world.editor, database, host["id"])
    config = Config(BACKEND_DIR / "alembic.ini")
    previous = ScriptDirectory.from_config(config).get_revision("7c2e19b4d05a").down_revision
    try:
        async with engine.connect() as writer:
            # Another view of the page, added while the downgrade starts.
            await writer.execute(
                text(
                    "INSERT INTO database_views "
                    "(id, database_id, name, layout, page_id, created_at, updated_at) "
                    "SELECT gen_random_uuid(), database_id, 'Late', layout, page_id, "
                    "created_at, updated_at FROM database_views WHERE id = :id"
                ),
                {"id": own["id"]},
            )
            downgrade = asyncio.create_task(asyncio.to_thread(command.downgrade, config, previous))
            await wait_for_waiters(1)
            await writer.commit()
        await downgrade
        async with engine.connect() as connection:
            left = await connection.scalars(
                text("SELECT name FROM database_views WHERE database_id = :id"),
                {"id": database["id"]},
            )
            assert left.all() == [database["views"][0]["name"]]
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_whiteboard_icon_downgrade_drops_the_column(world: World) -> None:
    board = await create_whiteboard(world.owner, world.general, "Roadmap", icon="🚀")
    config = Config(BACKEND_DIR / "alembic.ini")
    previous = "a820fa6e3101"
    try:
        await asyncio.to_thread(command.downgrade, config, previous)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == previous
            )
            assert not await connection.scalar(
                text("""
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = 'whiteboards'
                        AND column_name = 'icon'
                    )
                    """)
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")

    restored = await world.owner.client.get(f"/whiteboards/{board['id']}")
    assert restored.status_code == 200, restored.text
    assert (restored.json()["title"], restored.json()["icon"]) == ("Roadmap", None)


@pytest.mark.parametrize("retained", ["form view", "public submission provenance"])
async def test_forms_migration_refuses_to_drop_feature_data(
    world: World, db: AsyncSession, retained: str
) -> None:
    database = await create_database(world.owner, world.general)
    if retained == "form view":
        view = await world.owner.client.post(
            f"/databases/{database['id']}/views", json={"name": "Intake", "layout": "form"}
        )
        assert view.status_code == 201, view.text
    else:
        row = await create_row(world.owner, database)
        await db.execute(
            update(DatabaseRow)
            .where(DatabaseRow.id == uuid.UUID(row["id"]))
            .values(public_form_submission=True)
        )
        await db.commit()

    with pytest.raises(DBAPIError, match=f"Cannot downgrade database forms while {retained}"):
        await run_migration(FORMS_REVISION, downgrade=True)
    assert await db.scalar(text("SELECT to_regclass('database_forms')")) == "database_forms"


ATTACHMENT_PURPOSE = "8e4dbf105a43"


async def test_attachment_purpose_backfill_follows_what_points_at_each_attachment(
    api: Api, world: World, db: AsyncSession, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.config import get_settings
    from syna.storage import tasks as storage_tasks

    from .documents import PNG

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    client = world.editor.client
    memory_file = await client.post(
        f"/projects/{world.general}/files", files=[("files", ("notes.txt", b"notes", "text/plain"))]
    )
    assert memory_file.status_code == 201, memory_file.text
    agent, created = await api.token(world.editor)
    by_agent = await agent.post(
        f"/projects/{world.general}/files", files=[("files", ("agent.txt", b"agent", "text/plain"))]
    )
    assert by_agent.status_code == 201, by_agent.text
    in_page = await client.post(
        f"/projects/{world.general}/attachments", files={"file": ("a.txt", b"a", "text/plain")}
    )
    assert in_page.status_code == 201, in_page.text
    doc = await page(world.editor, world.general, "Covered")
    cover = await client.post(
        f"/pages/{doc['id']}/cover", files={"file": ("cover.png", PNG, "image/png")}
    )
    assert cover.status_code == 200, cover.text
    board = await create_whiteboard(world.editor, world.general, "Sketch")
    image = await client.post(
        f"/whiteboards/{board['id']}/images", files={"file": ("logo.png", PNG, "image/png")}
    )
    assert image.status_code == 201, image.text

    await run_migration(ATTACHMENT_PURPOSE, downgrade=True)
    await run_migration(ATTACHMENT_PURPOSE)

    rows = await db.execute(text("SELECT id::text, purpose FROM attachments"))
    purposes = {row.id: row.purpose for row in rows}
    assert purposes[memory_file.json()[0]["attachment_id"]] == "memory_file"
    assert purposes[in_page.json()["id"]] == "page"
    assert sorted(purposes.values()) == [
        "cover",
        "memory_file",
        "memory_file",
        "page",
        "whiteboard",
    ]
    with pytest.raises(DBAPIError, match="ck_attachments_purpose"):
        await db.execute(text("UPDATE attachments SET purpose = 'unknown'"))
    await db.rollback()

    # Again after a failure: what was committed is not done twice.
    await run_migration(ATTACHMENT_PURPOSE)
    column = (
        await db.execute(
            text(
                "SELECT is_nullable, column_default FROM information_schema.columns "
                "WHERE table_name = 'attachments' AND column_name = 'purpose'"
            )
        )
    ).one()
    # Nullable, without a default: a writer older than the column, still running while the
    # upgrade rolls out, leaves it empty rather than wrong.
    assert column.is_nullable == "YES"
    assert column.column_default is None
    indexes = (
        await db.execute(
            text(
                "SELECT c.relname, i.indisvalid FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname IN ('ix_attachments_project_id_purpose_created_at', "
                "'ix_attachments_project_id_sha256', 'ix_attachments_id')"
            )
        )
    ).all()
    assert sorted(indexes) == [
        ("ix_attachments_id", True),
        ("ix_attachments_project_id_purpose_created_at", True),
        ("ix_attachments_project_id_sha256", True),
    ]
    # An older writer stores a file added to a page, and a file in memory by an agent
    # (an attachment it leaves without purpose, token nor client).
    await db.execute(
        text(
            "INSERT INTO attachments (workspace_id, project_id, level_rank, file_name, "
            "content_type, size_bytes, sha256, storage_key) "
            "VALUES (:workspace, :project, 10, 'old.txt', 'text/plain', 1, 'x', 'old-writer')"
        ),
        {"workspace": world.acme, "project": world.general},
    )
    agent_file = by_agent.json()[0]["attachment_id"]
    await db.execute(
        text("UPDATE attachments SET purpose = NULL, created_by_token_id = NULL WHERE id = :id"),
        {"id": agent_file},
    )
    await db.commit()
    assert (
        await db.scalar(text("SELECT purpose FROM attachments WHERE storage_key = 'old-writer'"))
        is None
    )

    assert await storage_tasks.classify_attachments() == 2
    rows = await db.execute(
        text(
            "SELECT storage_key, id::text, purpose, created_by_token_id::text AS token "
            "FROM attachments WHERE storage_key = 'old-writer' OR id = :id"
        ),
        {"id": agent_file},
    )
    classified = {row.id if row.storage_key != "old-writer" else "old": row for row in rows}
    assert classified["old"].purpose == "page"
    assert (classified[agent_file].purpose, classified[agent_file].token) == (
        "memory_file",
        created["id"],
    )
    assert await storage_tasks.classify_attachments() == 0


ATTACHMENT_BATCHES = "411b134a5ad6"


async def test_uploads_stored_before_the_batches_chain_within_ninety_seconds(
    api: Api, world: World, db: AsyncSession, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.config import get_settings

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    agent, created = await api.token(world.editor)
    ids = {}
    clients = {"a": world.editor.client, "b": world.editor.client, "c": agent, "e": agent}
    for name, client in clients.items():
        uploaded = await client.post(
            f"/projects/{world.general}/files",
            files=[("files", (f"{name}.txt", b"x", "text/plain"))],
        )
        assert uploaded.status_code == 201, uploaded.text
        ids[name] = uploaded.json()[0]["attachment_id"]
    for name in ("d", "f"):
        pasted = await world.editor.client.post(
            f"/projects/{world.general}/attachments",
            files={"file": (f"{name}.txt", b"x", "text/plain")},
        )
        assert pasted.status_code == 201, pasted.text
        ids[name] = pasted.json()["id"]
    # The person's uploads at 0, 60, 120 and 240 seconds: each within 90 seconds of the
    # previous one up to 120, so a chain and not a window from the first. The token's at 60.
    seconds = {"a": 0, "b": 60, "d": 120, "f": 240, "c": 60, "e": 100}
    for name, offset in seconds.items():
        await db.execute(
            text(
                "UPDATE attachments SET created_at = now() - interval '1 day' "
                "+ make_interval(secs => :seconds) WHERE id = :id"
            ),
            {"seconds": offset, "id": ids[name]},
        )
    await db.commit()

    await run_migration(ATTACHMENT_BATCHES, downgrade=True)
    await run_migration(ATTACHMENT_BATCHES)

    rows = await db.execute(
        text("SELECT id::text, upload_batch_id::text, created_by_token_id::text FROM attachments")
    )
    stored = {row.id: (row.upload_batch_id, row.created_by_token_id) for row in rows}
    # Nothing written for the batches: the files of the project group them as they read them.
    assert {batch for batch, _ in stored.values()} == {None}
    assert stored[ids["c"]][1] == created["id"]
    assert stored[ids["a"]][1] is None
    listed = await world.editor.client.get(f"/projects/{world.general}/files")
    assert listed.status_code == 200, listed.text
    batch = {
        name: next(f["batch_id"] for f in listed.json()["files"] if f["name"] == f"{name}.txt")
        for name in ids
    }
    assert batch["a"] == batch["b"] == batch["d"]
    assert len({batch["a"], batch["f"], batch["c"]}) == 3
    assert batch["c"] == batch["e"]
    assert not set(batch.values()) & set(ids.values())


ATTACHMENT_REFERENCES = "e65ee18b7d27"


async def test_attachment_references_backfill_from_the_stored_content(
    world: World, db: AsyncSession
) -> None:
    from syna.pages import tasks as page_tasks

    from .test_whiteboards_embedding import page as create_page
    from .test_whiteboards_embedding import store

    shown = str(uuid.uuid4())
    host = await create_page(world.editor, world.general, "Host")
    await store(
        host["id"],
        {
            "type": "blockContainer",
            "attrs": {"id": str(uuid.uuid4())},
            "content": [
                {"type": "image", "attrs": {"url": f"/api/v1/attachments/{shown}/content"}}
            ],
        },
    )
    query = text(
        "SELECT target_id::text FROM page_references "
        "WHERE page_id = :page AND target_type = 'attachment'"
    )

    # The revision sets the targets it knew: the ones of later revisions come back after it.
    targets = text(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'ck_page_references_target_type'"
    )
    head_targets = await db.scalar(targets)
    await db.rollback()
    await run_migration(ATTACHMENT_REFERENCES, downgrade=True)
    assert (await db.scalars(query, {"page": host["id"]})).all() == []
    await db.rollback()
    await run_migration(ATTACHMENT_REFERENCES)
    assert (await db.scalars(query, {"page": host["id"]})).all() == [shown]
    await db.execute(
        text(
            "ALTER TABLE page_references DROP CONSTRAINT ck_page_references_target_type, "
            f"ADD CONSTRAINT ck_page_references_target_type {head_targets}"
        )
    )
    await db.commit()

    # A writer older than the revision, still running, synced the page: its references
    # lack the file. Once the upgrade is rolled out, the worker marks the page for sync.
    await db.execute(text("DELETE FROM page_references WHERE target_type = 'attachment'"))
    await db.commit()
    assert await page_tasks.reconcile_attachment_references() == 0
    await db.execute(
        text(
            "UPDATE instance_settings SET updated_at = now() - interval '10 minutes' "
            "WHERE key = :key"
        ),
        {"key": page_tasks.RECONCILE_KEY},
    )
    await db.commit()
    assert await page_tasks.reconcile_attachment_references() == 1
    marked = text("SELECT memory_sync_requested_at IS NOT NULL FROM pages WHERE id = :page")
    assert await db.scalar(marked, {"page": host["id"]})
    await page_tasks.sync_memory.func(page_id=host["id"])
    assert (await db.scalars(query, {"page": host["id"]})).all() == [shown]
    # Once only.
    assert await page_tasks.reconcile_attachment_references() == 0
    gate = text("SELECT count(*) FROM instance_settings WHERE key = :key")
    assert await db.scalar(gate, {"key": page_tasks.RECONCILE_KEY}) == 0


@pytest.mark.parametrize("table", ["page_references", "whiteboard_references"])
async def test_reference_target_checks_match_the_models(table: str) -> None:
    import re

    from sqlalchemy import CheckConstraint
    from sqlalchemy.dialects import postgresql

    [model] = [
        constraint
        for constraint in Base.metadata.tables[table].constraints
        if isinstance(constraint, CheckConstraint) and "target_type" in str(constraint.sqltext)
    ]
    async with engine.connect() as connection:
        installed = await connection.scalar(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": f"ck_{table}_target_type", "table": table},
        )
    values = re.compile(r"'([a-z_]+)'")
    declared = model.sqltext.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    assert set(values.findall(installed)) == set(values.findall(str(declared)))
    expected = {"memory_item", "page", "whiteboard"}
    if table == "page_references":
        expected.update({"attachment", "synced_block", "invite"})
    assert set(values.findall(installed)) == expected


SYNCED_BLOCKS = "2a37d0f453d1"
SYNCED_BLOCKS_PARENT = "df579cbc818e"


async def test_synced_blocks_upgrade_runs_again_after_an_interruption() -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    # Stopped after its tables were committed, before the revision was recorded.
    await asyncio.to_thread(command.stamp, config, SYNCED_BLOCKS_PARENT)
    try:
        await asyncio.to_thread(command.upgrade, config, SYNCED_BLOCKS)
    finally:
        await asyncio.to_thread(command.stamp, config, "head")
    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT to_regclass('synced_blocks')")) is not None


LAST_IMPORT_FROM_DELIVERIES = "9cf195a64083"


async def test_last_import_backfills_from_the_latest_delivery_applied(
    world: World, db: AsyncSession
) -> None:
    from datetime import UTC, datetime

    from syna.connections.models import Connection as SourceConnection
    from syna.connections.models import DeliveryStatus, WebhookDelivery

    from .test_connections_engine import connect

    def at(day: int) -> datetime:
        return datetime(2026, 11, day, 9, tzinfo=UTC)

    options = {
        "connector": "webhook",
        "config": {"authentication": "bearer"},
        "secrets": {"secret": "a-long-enough-shared-secret"},
    }
    idle, noted_later, noted_earlier, unsent = [
        await connect(db, world, **options) for _ in range(4)
    ]
    last = {idle: None, noted_later: at(20), noted_earlier: at(2), unsent: None}
    for connection_id, value in last.items():
        await db.execute(
            update(SourceConnection)
            .where(SourceConnection.id == connection_id)
            .values(last_success_at=value)
        )
    for connection_id in (idle, noted_later, noted_earlier):
        db.add_all(
            [
                WebhookDelivery(
                    connection_id=connection_id,
                    status=DeliveryStatus.PROCESSED,
                    processed_at=at(5),
                ),
                WebhookDelivery(
                    connection_id=connection_id,
                    status=DeliveryStatus.PROCESSED,
                    processed_at=at(10),
                ),
                # Neither a delivery waiting nor one refused is an import.
                WebhookDelivery(connection_id=connection_id, status=DeliveryStatus.PENDING),
                WebhookDelivery(
                    connection_id=connection_id,
                    status=DeliveryStatus.DUPLICATE,
                    processed_at=at(15),
                ),
            ]
        )
    await db.commit()

    await run_migration(LAST_IMPORT_FROM_DELIVERIES)

    rows = await db.execute(
        select(SourceConnection.id, SourceConnection.last_success_at).where(
            SourceConnection.id.in_(last)
        )
    )
    assert dict(rows.all()) == {
        idle: at(10),
        noted_later: at(20),
        noted_earlier: at(10),
        unsent: None,
    }


async def test_going_back_leaves_no_writer_that_older_code_does_not_know(
    world: World, db: AsyncSession
) -> None:
    from syna.whiteboards.models import Whiteboard

    page = await new_page(world.editor, world.general, "Written from another server")
    other = await new_page(world.editor, world.general, "Written by an agent")
    board = await create_whiteboard(world.editor, world.general, "Drawn from another server")
    link = {"agent": "link", "token_id": None, "client_name": "Home", "level_rank": 0}
    agent = {**link, "agent": "mcp"}
    for page_id, writer in ((page["id"], link), (other["id"], agent)):
        await db.execute(
            update(Page)
            .where(Page.id == uuid.UUID(page_id))
            .values(updated_by_agent=writer, created_by_agent=writer)
        )
    await db.execute(
        update(Whiteboard)
        .where(Whiteboard.id == uuid.UUID(board["id"]))
        .values(updated_by_agent=link)
    )
    await db.commit()

    await run_migration("d4b8f1a6c273", downgrade=True)
    try:
        writers = {
            str(row.id): (row.updated_by_agent, row.created_by_agent)
            for row in await db.execute(
                select(Page.id, Page.updated_by_agent, Page.created_by_agent)
            )
        }
        assert writers[page["id"]] == (None, None)
        assert writers[other["id"]] == (agent, agent)
        assert await db.scalar(select(Whiteboard.updated_by_agent)) is None
    finally:
        await db.rollback()
        await run_migration("d4b8f1a6c273")


async def test_going_back_turns_new_kinds_of_dependency_into_older_ones(
    world: World, db: AsyncSession
) -> None:
    from syna.comments.models import Comment
    from syna.pages.models import ContentDependency

    from .test_comments import open_thread

    page = await new_page(world.editor, world.general, "Commented")
    thread = (await open_thread(world.editor, page["id"]))["thread"]
    comment_id = await db.scalar(
        select(Comment.id).where(Comment.thread_id == uuid.UUID(thread["id"]))
    )
    page_id, source, gone = uuid.UUID(page["id"]), uuid.uuid4(), uuid.uuid4()

    def record(kind: str, target: uuid.UUID, *sources: uuid.UUID, elements=None):
        return ContentDependency(
            workspace_id=uuid.UUID(world.acme),
            target_kind=kind,
            target_id=target,
            source_ids=list(sources),
            element_ids=elements,
        )

    records = {
        "blocks": record("page_blocks", page_id, source, elements=["a"]),
        "past": record("page_blocks_past", page_id, source, elements=["b"]),
        "values": record("page_values", page_id, source, elements=["c"]),
        "past_values": record("page_values_past", page_id, source, elements=["d"]),
        "comment": record("comment", comment_id, source, page_id),
        "of_page": record("comment", comment_id, page_id),
        "gone": record("comment", gone, source),
    }
    db.add_all(records.values())
    await db.commit()
    ids = {name: row.id for name, row in records.items()}

    await run_migration("a9e0c4d17b52", downgrade=True)
    try:
        now = {
            row.id: (row.target_kind, row.target_id, row.source_ids, row.element_ids)
            for row in await db.scalars(
                select(ContentDependency).execution_options(populate_existing=True)
            )
        }
        assert {name: now.get(row_id) for name, row_id in ids.items()} == {
            "blocks": ("page_blocks", page_id, [source], ["a"]),
            "past": ("page_blocks", page_id, [source], ["b"]),
            "values": ("page", page_id, [source], None),
            "past_values": ("page", page_id, [source], None),
            "comment": ("page", page_id, [source], None),
            "of_page": None,
            "gone": None,
        }
    finally:
        await db.rollback()
        await run_migration("a9e0c4d17b52")
        # The tables it made again have what a later revision added to them.
        await run_migration("e6b2d9f4a183")


async def test_what_agents_spent_this_month_counts_for_who_made_them(world, db):
    from syna.agents.runner import this_month

    config = Config(BACKEND_DIR / "alembic.ini")
    made = await world.owner.client.post(
        f"/workspaces/{world.acme}/agents", json=agent_setup(world)
    )
    assert made.status_code == 201, made.text
    month = this_month()
    for when, cost in ((month, 3), (month - timedelta(days=1), 40)):
        await db.execute(
            text("""
                INSERT INTO agent_spending (agent_id, month, cost_usd)
                VALUES (:agent, date_trunc('month', CAST(:day AS date)), :cost)
            """),
            {"agent": made.json()["id"], "day": when, "cost": cost},
        )
    await db.commit()
    try:
        await asyncio.to_thread(command.downgrade, config, "e6b2d9f1c840")
        await asyncio.to_thread(command.upgrade, config, "head")
        kept = await db.execute(text("SELECT user_id, month, cost_usd FROM agent_person_spending"))
        assert [tuple(row) for row in kept] == [(world.owner.id, month, 3)]
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")
