"""An audit entry never tells its reader more than they could read directly."""

import ast
import json
import pathlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import syna
from syna import events
from syna.audiences import service as audiences
from syna.automations.models import AutomationRun, RunStatus
from syna.db import SessionLocal
from syna.mcp.server import rate_limit
from syna.memory import service as memory_service
from syna.pages.service import _AUDITED_REFERENCES

from .automation_support import create_rule
from .conftest import Api, World
from .database_support import create_database, create_row
from .mcp_support import connect, ok
from .search_support import imported
from .test_pages import write
from .test_whiteboards_nesting import page


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


def mentions(event: dict, ids: set[str]) -> bool:
    return event["target_id"] in ids or any(value in json.dumps(event["metadata"]) for value in ids)


async def test_entries_about_content_follow_what_the_reader_can_read(
    api: Api, world: World
) -> None:
    """The admin (clearance 20) reads the log; the owner works on content at level 30."""
    suppliers = await create_database(world.owner, world.general, "Suppliers", level_rank=0)
    plain = (await create_row(world.owner, suppliers, "Plain", level_rank=0))["id"]
    vault = (await create_row(world.owner, suppliers, "Vault", level_rank=30))["id"]
    ledger = await create_database(world.owner, world.general, "Ledger", level_rank=30)
    board = await world.owner.client.post(
        f"/projects/{world.general}/whiteboards", json={"title": "Plans", "level_rank": 30}
    )
    assert board.status_code == 201, board.text
    board_id = board.json()["id"]
    hidden = {vault, ledger["id"], board_id}

    _, created = await api.token(world.owner)
    async with connect(created["token"]) as client:
        await ok(client, "update_page", id=vault, markdown="Gold.", mode="append")
        copy = (await ok(client, "duplicate_row", row_id=vault)).data["row"]["id"]
        hidden.add(copy)
        for reader, visible in ((world.owner, True), (world.admin, False)):
            writes = await api.audit(reader, world.acme, action="mcp.write")
            assert any(e["target_id"] == copy for e in writes) == visible
        await ok(client, "trash_rows", database_id=suppliers["id"], row_ids=[plain, vault])
        await ok(client, "restore_rows", database_id=suppliers["id"], row_ids=[plain])
        await ok(client, "create_view", database_id=ledger["id"], name="Totals")
        await ok(client, "add_property", database_id=ledger["id"], name="Amount", type="number")
        await ok(client, "rename_whiteboard", whiteboard_id=board_id, title="Secret plans")
    bulk = await world.owner.client.post(
        f"/databases/{suppliers['id']}/rows/bulk-restore", json={"row_ids": [vault]}
    )
    assert bulk.status_code == 200, bulk.text

    everything = await api.audit(world.owner, world.acme)
    seen = await api.audit(world.admin, world.acme)

    tools = [e["metadata"]["tool"] for e in everything if e["action"] == "mcp.write"]
    assert sorted(tools) == sorted(
        [
            "trash_rows",
            "restore_rows",
            "update_page",
            "create_view",
            "add_property",
            "rename_whiteboard",
        ]
    )
    assert [e for e in everything if mentions(e, hidden)]
    # Trashing the source withdraws the copy even if the source is later restored.
    assert [e for e in everything if mentions(e, {copy})] == []
    # Nothing about the restricted row, database or board: no id, no count.
    assert [e for e in seen if mentions(e, hidden)] == []
    assert [e["metadata"]["tool"] for e in seen if e["action"] == "mcp.write"] == ["restore_rows"]
    [restored] = [e for e in seen if e["action"] == "database_row.bulk_restore"]
    assert restored["metadata"]["row_ids"] == [plain]
    assert [e for e in seen if e["action"] == "database_row.bulk_trash"] == []
    assert len([e for e in everything if e["action"] == "database_row.bulk_restore"]) == 2
    # What the admin reads is listed as before.
    assert any(e["action"] == "database.create" and e["target_id"] == suppliers["id"] for e in seen)


async def test_content_deleted_since_is_known_only_to_who_reads_everything(
    api: Api, world: World
) -> None:
    suppliers = await create_database(world.owner, world.general, "Suppliers", level_rank=0)
    plain = (await create_row(world.owner, suppliers, "Plain", level_rank=0))["id"]
    vault = (await create_row(world.owner, suppliers, "Vault", level_rank=30))["id"]
    for row in (plain, vault):
        assert (await world.owner.client.delete(f"/database-rows/{row}")).status_code == 204
        purged = await world.owner.client.post(f"/database-rows/{row}/purge")
        assert purged.status_code == 204, purged.text

    owner = await api.audit(world.owner, world.acme)
    admin = await api.audit(world.admin, world.acme)

    assert {plain, vault} <= {e["target_id"] for e in owner}
    # Nothing tells what a row deleted since was: the admin does not read every level.
    assert {plain, vault} & {e["target_id"] for e in admin} == set()
    assert any(e["action"] == "database.create" for e in admin)


async def test_revision_audit_requires_access_to_the_target_and_restore_source(
    api: Api, world: World, db: AsyncSession
) -> None:
    plan = await page(world.owner, world.general, "Plan", level_rank=30)
    url = f"/pages/{plan['id']}"
    owner = world.owner.client
    await write(world.owner, plan, "Restricted plan")
    source = (await owner.post(f"{url}/revisions", json={})).json()
    restored = await owner.post(f"{url}/revisions/{source['id']}/restore")
    assert restored.status_code == 201, restored.text
    await write(world.owner, plan, "Public plan")
    lowered = await owner.put(f"{url}/level", json={"level_rank": 0, "confirm_lowering": True})
    assert lowered.status_code == 200, lowered.text
    public = (await owner.post(f"{url}/revisions", json={})).json()

    # Exercise the reference independently of the target's visibility.
    reference = await events.emit(
        db,
        "page_revision.create",
        workspace_id=world.acme,
        target_type="page_revision",
        target_id=public["id"],
        metadata={"page_id": plan["id"], "kind": "restore", "restored_from_id": source["id"]},
    )
    await db.commit()
    assert reference.target_id == public["id"]

    restricted = {source["id"], restored.json()["id"]}
    everything = await api.audit(world.owner, world.acme, action="page_revision.create")
    assert {entry["target_id"] for entry in everything} == restricted | {public["id"]}
    assert sum(entry["metadata"]["restored_from_id"] == source["id"] for entry in everything) == 2
    visible = await api.audit(world.admin, world.acme, action="page_revision.create")
    assert [entry["target_id"] for entry in visible] == [public["id"]]
    assert not any(mentions(entry, restricted) for entry in visible)


async def test_the_pages_of_the_log_follow_the_same_rule(api: Api, world: World) -> None:
    suppliers = await create_database(world.owner, world.general, "Suppliers", level_rank=0)
    for rank in (0, 30, 0, 30, 0):
        await create_row(world.owner, suppliers, f"Row {rank}", level_rank=rank)
    vault = await create_row(world.owner, suppliers, "Vault", level_rank=30)
    await world.owner.client.post(
        f"/databases/{suppliers['id']}/rows/bulk-trash", json={"row_ids": [vault["id"]]}
    )
    expected = [e["id"] for e in await api.audit(world.admin, world.acme)]

    paged: list[str] = []
    cursor = None
    while True:
        params = {"limit": 1, **({"cursor": cursor} if cursor else {})}
        response = await world.admin.client.get(f"/workspaces/{world.acme}/audit", params=params)
        assert response.status_code == 200, response.text
        paged += [e["id"] for e in response.json()["items"]]
        cursor = response.json()["next_cursor"]
        if cursor is None:
            break

    assert paged == expected


async def test_moves_level_changes_and_attachments_follow_the_same_rule(
    api: Api, world: World
) -> None:
    """What an entry counts is content too: the pages a move took along, the sub-pages a
    level change raised, an attachment with its level and size. The admin (clearance 20)
    reads none of it once one of them is above them."""
    handbook = await page(world.owner, world.general, "Handbook", level_rank=0)
    under = {"parent_id": handbook["id"]}
    plain = await page(world.owner, world.general, "Plain", level_rank=0, **under)
    vault = await page(world.owner, world.general, "Vault", level_rank=30, **under)
    raised = await world.owner.client.put(f"/pages/{handbook['id']}/level", json={"level_rank": 10})
    assert raised.status_code == 200, raised.text
    labs = await api.create_project(world.owner, world.acme, "Labs")
    moved = await world.owner.client.post(
        f"/pages/{handbook['id']}/move",
        json={"project_id": labs["id"], "parent_id": None, "confirm_widening": True},
    )
    assert moved.status_code == 200, moved.text
    files = {}
    for name, level in (("plan.txt", 10), ("salaries.txt", 30)):
        uploaded = await world.owner.client.post(
            f"/projects/{world.general}/attachments",
            files={"file": (name, b"data", "text/plain")},
            data={"level_rank": str(level)},
        )
        assert uploaded.status_code == 201, uploaded.text
        files[name] = uploaded.json()["id"]

    def about(events: list[dict], target: str) -> set[str]:
        return {e["action"] for e in events if e["target_id"] == target}

    owner = await api.audit(world.owner, world.acme)
    admin = await api.audit(world.admin, world.acme)
    # The owner reads every level: the entries hold what an auditor needs.
    assert {"page.change_level", "page.move"} <= about(owner, handbook["id"])
    [move] = [e for e in owner if e["action"] == "page.move"]
    assert {handbook["id"], plain["id"], vault["id"]} == set(move["metadata"]["page_ids"])
    [level] = [e for e in owner if e["action"] == "page.change_level"]
    assert level["metadata"]["page_ids"] == [plain["id"]]
    assert about(owner, files["salaries.txt"]) == {"attachment.create"}
    # The move took a page the admin cannot read along: it says nothing to them.
    assert "page.move" not in about(admin, handbook["id"])
    assert "page.change_level" in about(admin, handbook["id"])
    assert about(admin, files["plan.txt"]) == {"attachment.create"}
    assert about(admin, files["salaries.txt"]) == set()
    assert not any(mentions(e, {vault["id"], files["salaries.txt"]}) for e in admin)

    # The sub-page the level change raised goes above the admin: its count goes with it.
    higher = await world.owner.client.put(f"/pages/{plain['id']}/level", json={"level_rank": 30})
    assert higher.status_code == 200, higher.text
    admin = await api.audit(world.admin, world.acme)
    assert about(admin, handbook["id"]) & {"page.change_level", "page.move"} == set()


async def test_entries_about_memory_items_follow_what_the_reader_can_read(
    api: Api, world: World
) -> None:
    """A note above the admin's clearance: neither its creation nor the agent's write that
    made it says anything to them. One they can read is listed, until it is deleted for
    good: then only who reads every level knows it existed."""
    _, created = await api.token(world.owner)
    async with connect(created["token"]) as client:
        secret = await ok(
            client, "create_note", project_id=world.general, text="Salaries.", level_rank=30
        )
        plain = await ok(
            client, "create_note", project_id=world.general, text="Menu.", level_rank=0
        )
    secret_id = secret.data["item"]["id"]
    plain_id = plain.data["item"]["id"]

    owner = await api.audit(world.owner, world.acme)
    admin = await api.audit(world.admin, world.acme)
    assert {"memory_item.create", "mcp.write"} <= {
        e["action"] for e in owner if mentions(e, {secret_id})
    }
    assert [e for e in admin if mentions(e, {secret_id})] == []
    assert {"memory_item.create", "mcp.write"} <= {
        e["action"] for e in admin if mentions(e, {plain_id})
    }

    async with SessionLocal() as session:
        await memory_service.purge_item(session, uuid.UUID(plain_id))
        await session.commit()
    assert [e for e in await api.audit(world.admin, world.acme) if mentions(e, {plain_id})] == []
    assert [e for e in await api.audit(world.owner, world.acme) if mentions(e, {plain_id})]


async def test_an_audited_run_hides_historical_inputs_the_reader_cannot_read(
    api: Api, world: World, db: AsyncSession
) -> None:
    target = await imported(db, world.general, "Readable target")
    source = await imported(db, world.general, "Restricted input", level_rank=30)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Summarise items",
        project_id=world.general,
        trigger={"type": "memory_item"},
        action={"type": "summarise", "min_chars": 1},
    )
    run = AutomationRun(
        workspace_id=uuid.UUID(world.acme),
        rule_id=uuid.UUID(rule["id"]),
        target_type="memory_item",
        target_id=target.id,
        trigger="memory_item",
        dedupe_key="historical",
        status=RunStatus.SUCCEEDED,
        input_ids=[source.id],
    )
    db.add(run)
    await db.flush()
    await events.emit(
        db,
        "automation_rule.run",
        workspace_id=run.workspace_id,
        target_type="automation_rule",
        target_id=run.rule_id,
        metadata={"run_id": run.id, "target_id": target.id, "input_ids": [source.id], "read": 1},
    )
    await db.commit()
    assert await api.audit(world.owner, world.acme, action="automation_rule.run")

    await memory_service.purge_item(db, source.id)
    await db.commit()
    assert await api.audit(world.admin, world.acme, action="automation_rule.run") == []


async def test_entries_about_a_private_item_purged_since_say_nothing_outside_its_audience(
    api: Api, world: World, db: AsyncSession
) -> None:
    """The owner reads every level of every project but is not in the audience of a fact
    an agent recorded: once the fact is purged, the log still says nothing about it."""
    dm = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.editor.id, world.admin.id]
    )
    await db.commit()
    evidence = await imported(db, world.general, "Standup", "Private notes.", audience_id=dm.id)
    _, created = await api.token(world.editor, include_conversations=True)
    async with connect(created["token"]) as client:
        fact = await ok(client, "add_fact", text="Private.", evidence_ids=[str(evidence.id)])
    fact_id = fact.data["item"]["id"]
    trashed = await world.editor.client.delete(f"/memory/items/{fact_id}")
    assert trashed.status_code == 204, trashed.text
    owner = await api.audit(world.owner, world.acme)
    assert [e for e in owner if mentions(e, {fact_id})] == []

    async with SessionLocal() as session:
        assert await memory_service.purge_expired(
            session, now=datetime.now(UTC) + timedelta(days=3650)
        )
        await session.commit()
    for reader in (world.owner, world.admin):
        assert [e for e in await api.audit(reader, world.acme) if mentions(e, {fact_id})] == []


async def test_entries_naming_a_page_purged_since_say_nothing_to_who_could_not_read_it(
    api: Api, world: World
) -> None:
    """A version kept of a page above the admin names the page: once the page is purged,
    the entry still says nothing to them."""
    vault = await page(world.owner, world.general, "Vault", level_rank=30)
    kept = await world.owner.client.post(f"/pages/{vault['id']}/revisions", json={"label": "v1"})
    assert kept.status_code == 201, kept.text
    assert (await world.owner.client.delete(f"/pages/{vault['id']}")).status_code == 204
    purged = await world.owner.client.post(f"/pages/{vault['id']}/purge")
    assert purged.status_code == 204, purged.text

    owner = await api.audit(world.owner, world.acme)
    admin = await api.audit(world.admin, world.acme)
    assert "page_revision.create" in {e["action"] for e in owner if mentions(e, {vault["id"]})}
    assert [e for e in admin if mentions(e, {vault["id"]})] == []


# --- Every key an audited event stores is classified -----------------------------

# Keys that name no content: people, projects, levels, audiences, settings, counts... (the
# conversation and proposal of an ``assistant.write`` are the asker's own Ask Syna ones; a
# saved project template is listed to who may use it, like a project, and what it carries
# is checked when it is used).
NAMES_NO_CONTENT = {
    # Taken out before the event is written: they only tell what an assistant added.
    "derived", "derived_within",
    # The scanned pages of a file are still being read.
    "incomplete",
    # The address of a server a person linked, and that a session is one of a link.
    "linked", "server",
    # An import of Confluence or Jira: how its backup is read, and how much came and stayed.
    "groups_by_hand", "kept", "kept_pages", "nested_groups", "outcomes",
    "people_active", "places", "timezone",
    # An invitation, a membership or a group: until when, for whom, and who may add to it.
    "ends_on", "external", "group_ids", "people_duty_adds",
    # The model somebody chose.
    "model",
    # Who was given a page or is let into a database, never what is in it.
    "access", "guest", "include_inside", "people", "people_before", "user_ids", "narrowed",
    "abilities", "actions", "agent_id", "template", "write_projects",
    "action", "added", "agent_token_id", "all_projects", "allowed_domains", "api_key",
    "approver_id", "archive", "assignments",
    "app", "attachments", "attempts",
    "audience_after", "audience_before", "audience_id", "auth", "bot_id", "bot_user_id",
    "cause", "changed", "changes", "chosen", "days", "decision", "channels", "clearance_rank",
    "client_name", "code", "columns", "connection_id", "connector", "content_hash",
    "conversation_id", "count", "counts",
    "created", "created_at", "deleted",
    "default_level_rank",
    "degraded", "detail", "draft_revision", "edited", "elements", "email", "embeddings", "enabled",
    "ended_sessions",
    "error_code", "exclude_from_memory", "expires_at", "failures", "fields", "file_as",
    "files", "foreign", "format", "from", "from_days", "from_project_id",
    "full", "gained", "gained_access",
    "gained_by_role_and_clearance", "host", "identity_provider_id", "images",
    "item_types",
    "include_automations", "include_content",
    "include_conversations", "include_subpages", "instance_wide", "interval_days", "is_manager",
    "is_private",
    "issuer", "item_type", "items", "keep_pinned", "keep_saved", "keep_used", "private_channel",
    "kind", "language", "layout", "level_rank", "lost",
    "lost_access", "max_level_rank", "messages",
    "method", "mode", "model_calls", "moved", "name", "names", "no_answer",
    "oauth",
    "origin",
    "own", "owner_id", "pages",
    "platform", "preset",
    "passkey_id", "presented_sign_count", "previous", "previous_host", "previous_owner_id",
    "private", "project_id", "project_ids", "projects", "proposal_id", "provider",
    "public", "purged", "queued", "raised_descendants", "raised_skills", "rank", "reach", "read",
    "read_only",
    "reason", "reassign_to", "recovery_codes_left", "removed", "resolution", "review_status",
    "reviewer_id",
    "revision",
    "revocation", "revoked", "revoked_tokens", "role", "rollback_of", "rows", "run_id", "scope",
    "scopes",
    "secrets",
    "session_id", "size_bytes",
    "skipped", "slot", "source_project_id", "source_type", "state", "status", "stored_sign_count",
    "subpages", "synced",
    "target", "target_project_id", "target_type", "target_workspace_id", "template_id",
    "thread_deleted", "to", "to_days",
    "token",
    "stop_automations",
    "token_id", "token_name", "tool", "trigger", "two_step", "type", "unsent_scheduled_messages",
    "updated", "user_id",
    "verification_days", "verification_reset_on_edit", "version", "via", "visibility",
    "webhook_id", "widening", "written",
}  # fmt: skip
# Keys that name a part of what the event targets or references, and go with it: a message
# of the target conversation, a comment thread of the target, a property or view of the
# database, the rule of a draft, the rules of a connection. The whiteboard elements are
# consumed when recording provenance.
NAMES_PART_OF_TARGET = {
    "block_id", "derived_elements", "message_id", "rule_id", "rule_ids", "scheduled_message_id",
    "thread_id",
    "comment_id", "version_id",
    "property_id", "property_ids", "synced_block_id", "view_id",
}  # fmt: skip

_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _called(call: ast.Call) -> str | None:
    return (
        call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", None)
    )


def _own_nodes(function: _Function):
    """The nodes of a function, without those of the functions it defines."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, _Function):
            stack.extend(ast.iter_child_nodes(node))


def audited_metadata_keys() -> tuple[set[str], set[str]]:
    """Every key of the metadata of an audited event in the code, and the places where the
    metadata could not be followed to its keys.

    The metadata is followed through dict literals, variables assigned in the function or
    in the one it is defined in, the parameters of helpers into the arguments their callers
    pass, and a function a caller gives to be called for it (a lambda).
    """
    source = pathlib.Path(syna.__file__).parent
    trees = {path: ast.parse(path.read_text()) for path in sorted(source.rglob("*.py"))}
    enclosing = {
        inner: outer
        for tree in trees.values()
        for outer in ast.walk(tree)
        if isinstance(outer, _Function)
        for inner in _own_nodes(outer)
        if isinstance(inner, _Function)
    }
    keys: set[str] = set()
    unresolved: set[str] = set()
    followed: set[tuple[pathlib.Path, str, str]] = set()

    def parameters(function: _Function) -> list[str]:
        arguments = function.args
        return [a.arg for a in arguments.posonlyargs + arguments.args + arguments.kwonlyargs]

    # Who calls what, by name, and the names each file imports: read once, for every step.
    calls: dict[str, list[tuple[pathlib.Path, _Function, ast.Call]]] = {}
    imported: dict[pathlib.Path, set[str]] = {}
    for file, tree in trees.items():
        nodes = list(ast.walk(tree))
        imported[file] = {
            alias.name for node in nodes if isinstance(node, ast.ImportFrom) for alias in node.names
        }
        for caller in nodes:
            if isinstance(caller, _Function):
                for call in _own_nodes(caller):
                    if isinstance(call, ast.Call) and (name := _called(call)) is not None:
                        calls.setdefault(name, []).append((file, caller, call))

    def callers(path: pathlib.Path, function: _Function):
        for other, caller, call in calls.get(function.name, []):
            if other == path or function.name in imported[other]:
                yield other, caller, call

    def through(path: pathlib.Path, function: _Function, parameter: str) -> None:
        if (path, function.name, parameter) in followed:
            return
        followed.add((path, function.name, parameter))
        names = parameters(function)
        variadic = function.args.kwarg is not None and parameter == function.args.kwarg.arg
        for other, caller, call in callers(path, function):
            for keyword in call.keywords:
                if keyword.arg is None:
                    if variadic:
                        resolve(other, caller, keyword.value)
                elif variadic and keyword.arg not in names:
                    keys.add(keyword.arg)
                elif keyword.arg == parameter:
                    resolve(other, caller, keyword.value)
            if not variadic:
                index = names.index(parameter) - (names[:1] in (["self"], ["cls"]))
                if index < len(call.args):
                    resolve(other, caller, call.args[index])

    def resolve(path: pathlib.Path, function: _Function, value: ast.expr) -> None:
        match value:
            case ast.DictComp(
                key=ast.Name(id=key),
                generators=[
                    ast.comprehension(
                        target=ast.Tuple(elts=[ast.Name(id=source_key), ast.Name()]),
                        iter=ast.Call(
                            func=ast.Attribute(value=ast.Dict() as source, attr="items"),
                            args=[],
                            keywords=[],
                        ),
                    )
                ],
            ) if key == source_key:
                resolve(path, function, source)
                return
        if isinstance(value, ast.Dict):
            for key, item in zip(value.keys, value.values, strict=True):
                if key is None:
                    resolve(path, function, item)
                elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                    keys.add(key.value)
                else:
                    unresolved.add(f"{path.name}:{value.lineno}")
        elif isinstance(value, ast.IfExp):
            resolve(path, function, value.body)
            resolve(path, function, value.orelse)
        elif isinstance(value, ast.BoolOp):
            for item in value.values:
                resolve(path, function, item)
        elif isinstance(value, ast.Constant) and value.value is None:
            pass
        elif isinstance(value, ast.Lambda):
            resolve(path, function, value.body)
        elif (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and not value.args
            and not value.keywords
        ):
            # A function given for the metadata, called once it can be computed.
            resolve(path, function, value.func)
        elif isinstance(value, ast.Name) and (
            value.id in parameters(function)
            or (function.args.kwarg is not None and value.id == function.args.kwarg.arg)
        ):
            through(path, function, value.id)
        elif isinstance(value, ast.Name):
            assigned = False
            for node in _own_nodes(function):
                if not isinstance(node, ast.Assign | ast.AnnAssign) or node.value is None:
                    continue
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name) and target.id == value.id:
                        assigned = True
                        resolve(path, function, node.value)
                    elif (
                        isinstance(target, ast.Subscript)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == value.id
                        and isinstance(target.slice, ast.Constant)
                    ):
                        keys.add(target.slice.value)
            if not assigned and function in enclosing:
                resolve(path, enclosing[function], value)
            elif not assigned:
                unresolved.add(f"{path.name}:{value.lineno}")
        else:
            unresolved.add(f"{path.name}:{value.lineno}")

    for path, tree in trees.items():
        for function in ast.walk(tree):
            if not isinstance(function, _Function):
                continue
            for call in _own_nodes(function):
                if not (isinstance(call, ast.Call) and _called(call) == "emit"):
                    continue
                arguments = {keyword.arg: keyword.value for keyword in call.keywords}
                audit = arguments.get("audit")
                if isinstance(audit, ast.Constant) and audit.value is False:
                    continue
                if "metadata" in arguments:
                    resolve(path, function, arguments["metadata"])
    return keys, unresolved


def test_every_key_of_an_audited_event_is_known_to_name_content_or_not() -> None:
    """A key added to an audit call must be classified here or in the references of the
    restriction: otherwise an id of content could reach a reader who cannot read it."""
    keys, unresolved = audited_metadata_keys()
    assert unresolved == set(), "metadata whose keys cannot be followed: list them"
    references = set(_AUDITED_REFERENCES)
    classified = NAMES_NO_CONTENT | NAMES_PART_OF_TARGET
    assert references & classified == set()
    assert keys - references - classified == set()
    # The lists hold nothing that no event stores any longer.
    assert (references | classified) - keys == set()


async def test_paging_goes_on_when_the_last_entry_read_is_hidden_since(
    api: Api, world: World
) -> None:
    """The cursor carries where the page ended: an entry raised above the reader between two
    requests does not cut the log short."""
    first = await page(world.owner, world.general, "First", level_rank=0)
    last = await page(world.owner, world.general, "Last", level_rank=0)
    url = f"/workspaces/{world.acme}/audit"
    response = await world.admin.client.get(url, params={"limit": 1, "action": "page.create"})
    assert response.status_code == 200, response.text
    [newest] = response.json()["items"]
    assert newest["target_id"] == last["id"]
    raised = await world.owner.client.put(f"/pages/{last['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text

    cursor = response.json()["next_cursor"]
    following = await world.admin.client.get(
        url, params={"limit": 1, "action": "page.create", "cursor": cursor}
    )
    assert following.status_code == 200, following.text
    assert [e["target_id"] for e in following.json()["items"]] == [first["id"]]

    for forged in ("nonsense", "bm9uc2Vuc2U=", str(newest["id"])):
        refused = await world.admin.client.get(url, params={"cursor": forged})
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == "audit.invalid_cursor"
