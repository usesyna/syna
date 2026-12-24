from datetime import UTC, date, datetime

import pytest
from syna_connector_sdk import ItemType, PermissionLostError
from youtrack_fakes import (
    SITE,
    comment,
    connect,
    field,
    issue,
    ms,
    project,
    searches,
    user,
    youtrack,
)


def ids(result) -> list[str]:
    return [item.external_id for item in result.upserts]


async def test_an_issue_and_its_comment():
    source = youtrack([issue(1)], {"2-abc1": [comment(1)]})
    result = await connect(source).pull()
    ticket, remark = result.upserts
    assert (ticket.external_id, ticket.type) == ("2-abc1", ItemType.ISSUE)
    assert ticket.title == "ABC-1: Summary 1"
    assert ticket.body == "Description 1"
    assert ticket.url == f"{SITE}/issue/ABC-1"
    assert ticket.author.name == "Ada Lovelace"
    assert ticket.updated_at == datetime(2026, 2, 1, 10, tzinfo=UTC)
    assert ticket.labels == ("backend",)
    assert ticket.metadata == {
        "project": "ABC",
        "key": "ABC-1",
        "state": "In Progress",
        "type": "Bug",
        "priority": "Major",
        "assignee": "Grace Hopper",
    }
    assert (remark.external_id, remark.parent_external_id) == ("2-abc1#comment-4-1", "2-abc1")
    assert remark.body == "Comment 1"
    assert remark.updated_at == remark.created_at
    assert result.cursor == {"projects": {"ABC": {"updated": ms("2026-02-01T10:00:00")}}}


async def test_custom_fields_may_be_empty_multiple_or_missing():
    many = issue(
        1,
        resolved=ms("2026-02-01T09:00:00"),
        customFields=[
            field("State", None),
            field("Assignee", [user("Grace Hopper"), user("Alan Turing")]),
            field("Priority", []),
            field("Due Date", ms("2026-03-05T12:00:00")),
        ],
    )
    result = await connect(youtrack([many, issue(2, customFields=[])])).pull()
    first, second = result.upserts
    assert first.metadata == {
        "project": "ABC",
        "key": "ABC-1",
        "assignee": "Grace Hopper, Alan Turing",
        "due_date": "2026-03-05",
        "state_type": "completed",
    }
    assert second.metadata == {"project": "ABC", "key": "ABC-2"}


async def test_deleted_comments_are_removed():
    source = youtrack([issue(1)], {"2-abc1": [comment(1, deleted=True)]})
    result = await connect(source).pull()
    assert result.deletes == ["2-abc1#comment-4-1"]
    assert ids(result) == ["2-abc1"]


async def test_comments_can_be_left_out():
    source = youtrack([issue(1)], {"2-abc1": [comment(1)]})
    result = await connect(source, comments=False).pull()
    assert ids(result) == ["2-abc1"]
    assert not any(r.url.path.endswith("/comments") for r in source.requests)


async def test_every_page_of_comments_is_read():
    source = youtrack([issue(1)], {"2-abc1": [comment(n) for n in range(130)]})
    result = await connect(source).pull()
    assert len(result.upserts) == 131


async def test_the_next_sync_starts_an_hour_before_in_the_zone_of_the_account():
    source = youtrack([issue(1, "2026-01-01T10:00:00"), issue(2, "2026-02-01T10:00:00")])
    cursor = {"projects": {"ABC": {"updated": ms("2026-02-01T10:00:00")}}}
    result = await connect(source).pull(cursor)
    assert ids(result) == ["2-abc2"]
    # 10:00 UTC is 11:00 in Rome, minus the overlap.
    assert searches(source)[0]["query"] == (
        "project: {ABC} updated: 2026-02-01T10:00:00 .. * sort by: updated asc"
    )


async def test_an_unknown_zone_reads_a_day_more():
    source = youtrack([issue(1)], zone=None)
    cursor = {"projects": {"ABC": {"updated": ms("2026-02-01T10:00:00")}}}
    await connect(source).pull(cursor)
    assert "updated: 2026-01-31T09:00:00 .. *" in searches(source)[0]["query"]


async def test_the_start_date_bounds_the_first_sync():
    source = youtrack([issue(1, "2025-12-01T10:00:00"), issue(2)])
    result = await connect(source, start_date=date(2026, 1, 1)).pull()
    assert ids(result) == ["2-abc2"]


@pytest.mark.parametrize("zone", ["Europe/Rome", "America/Los_Angeles", None])
async def test_many_pages_are_read_from_the_newest_update(zone):
    issues = [issue(n, f"2026-02-{1 + n // 24:02}T{n % 24:02}:00:00") for n in range(250)]
    source = youtrack(issues, zone=zone)
    result = await connect(source, comments=False).pull()
    assert ids(result) == [i["id"] for i in issues]
    assert len(result.checkpoints) >= 3
    assert result.cursor["projects"]["ABC"]["updated"] == issues[-1]["updated"]
    if zone:
        assert [p["$skip"] for p in searches(source)] == ["0", "0", "0"]


async def test_a_later_sync_stays_after_the_start_date():
    source = youtrack([issue(1, "2026-01-01T00:10:00")])
    cursor = {"projects": {"ABC": {"updated": ms("2026-01-01T00:10:00")}}}
    await connect(source, start_date=date(2026, 1, 1)).pull(cursor)
    assert "updated: 2026-01-01T00:10:00 .. *" in searches(source)[0]["query"]


async def test_pages_updated_at_the_same_moment_do_not_loop():
    issues = [issue(n) for n in range(250)]
    source = youtrack(issues)
    result = await connect(source, comments=False).pull()
    assert sorted(ids(result)) == sorted(i["id"] for i in issues)
    assert len(ids(result)) == 250
    assert len(searches(source)) < 10


async def test_an_unreadable_project_does_not_stop_the_others():
    source = youtrack([issue(1)])
    result = await connect(source, projects=["GONE", "ABC"]).pull(raise_errors=False)
    assert ids(result) == ["2-abc1"]
    assert isinstance(result.error, PermissionLostError)
    assert "GONE" in result.error.message


async def test_two_projects_keep_their_own_position():
    source = youtrack(
        [issue(1), issue(1, "2026-02-03T10:00:00", short="OPS")],
        projects=[project(), project("OPS", 2)],
    )
    result = await connect(source, projects=["abc", "ops"]).pull()
    assert result.cursor["projects"] == {
        "ABC": {"updated": ms("2026-02-01T10:00:00")},
        "OPS": {"updated": ms("2026-02-03T10:00:00")},
    }
