from confluence_fakes import (
    API,
    ancestor,
    comment,
    confluence,
    connect,
    no_restrictions,
    page,
    restrictions,
)
from syna_connector_sdk.testing import MockSource


def restricted_page(number: int = 2, **kwargs):
    return page(number, read=restrictions(users=1), **kwargs)


def audit(result) -> list[tuple[str, str, bool]]:
    """What was emitted, as (action, id, restricted) in order."""
    rows = [("upsert", item.external_id, item.restricted) for item in result.upserts]
    rows += [("delete", external_id, False) for external_id in result.deletes]
    return sorted(rows)


async def test_restricted_pages_and_their_comments_are_not_imported_by_default():
    source = confluence(
        [page(1), restricted_page(2)],
        [comment(1, on=1), comment(2, on=2)],
    )
    result = await connect(source).pull()
    assert audit(result) == [
        ("delete", "30002", False),
        ("delete", "comment-40002", False),
        ("upsert", "30001", False),
        ("upsert", "comment-40001", False),
    ]


async def test_restricted_content_can_be_imported_with_the_mark():
    source = confluence(
        [page(1), restricted_page(2)],
        [comment(1, on=1), comment(2, on=2)],
    )
    result = await connect(source, restricted_content="import").pull()
    assert result.deletes == []
    assert audit(result) == [
        ("upsert", "30001", False),
        ("upsert", "30002", True),
        ("upsert", "comment-40001", False),
        ("upsert", "comment-40002", True),
    ]


async def test_a_restriction_to_a_group_counts_as_well():
    group_only = page(2, read=restrictions(groups=1))
    result = await connect(confluence([group_only]), comments=False).pull()
    assert result.deletes == ["30002"]


async def test_a_restriction_reported_only_by_its_size_counts_as_well():
    sized = page(2, read={"user": {"size": 2}, "group": {"size": 0}})
    result = await connect(confluence([sized]), comments=False).pull()
    assert result.deletes == ["30002"]


def ancestor_restrictions(source: MockSource, number: int, state: dict) -> None:
    source.add(
        "GET",
        f"{API}/content/{30000 + number}/restriction/byOperation/read",
        json={"operation": "read", "restrictions": state},
    )


async def test_a_restriction_on_an_ancestor_reaches_its_descendants():
    parent = ancestor(9)
    source = confluence(
        [page(1, ancestors=[parent]), page(2, ancestors=[parent]), page(3)],
        [comment(1, on=1)],
        unrestricted=False,
    )
    ancestor_restrictions(source, 9, restrictions(groups=1))
    result = await connect(source).pull()
    assert audit(result) == [
        ("delete", "30001", False),
        ("delete", "30002", False),
        ("delete", "comment-40001", False),
        ("upsert", "30003", False),
    ]
    # The ancestor is asked about once, however many pages are under it.
    asked = [
        r for r in source.requests if r.url.path.endswith("/30009/restriction/byOperation/read")
    ]
    assert len(asked) == 1


async def test_pages_under_a_restricted_ancestor_are_marked_when_imported():
    source = confluence([page(1, ancestors=[ancestor(8), ancestor(9)])], unrestricted=False)
    ancestor_restrictions(source, 8, no_restrictions())
    ancestor_restrictions(source, 9, restrictions(users=1))
    result = await connect(source, restricted_content="import", comments=False).pull()
    assert audit(result) == [("upsert", "30001", True)]


async def test_an_ancestor_the_account_cannot_read_counts_as_restricted():
    source = confluence([page(1, ancestors=[ancestor(9)])], unrestricted=False)
    source.add("GET", f"{API}/content/30009/restriction/byOperation/read", status=404)
    result = await connect(source, comments=False).pull()
    assert result.deletes == ["30001"]


async def test_ancestors_are_not_asked_about_when_the_page_is_restricted_itself():
    source = confluence([restricted_page(2, ancestors=[ancestor(9)])], unrestricted=False)
    result = await connect(source, comments=False).pull()
    assert result.deletes == ["30002"]
    assert [r for r in source.requests if "restriction" in r.url.path] == []


async def test_only_pages_among_the_ancestors_are_asked_about():
    # Folders and whiteboards have no restriction API: asking would fail.
    source = confluence(
        [page(1, ancestors=[ancestor(8, "folder"), ancestor(9)])], unrestricted=False
    )
    ancestor_restrictions(source, 9, no_restrictions())
    result = await connect(source, comments=False).pull()
    assert audit(result) == [("upsert", "30001", False)]
    assert [r.url.path for r in source.requests if "restriction" in r.url.path] == [
        "/wiki/rest/api/content/30009/restriction/byOperation/read"
    ]


async def test_a_comment_on_a_page_read_by_id_follows_that_page():
    source = confluence([], [comment(1, on=7), comment(2, on=8)])
    source.add("GET", f"{API}/content/30007", json=restricted_page(7))
    source.add("GET", f"{API}/content/30008", json=page(8))
    cursor = {"spaces": {"DOCS": {"comments": "2026-01-01T00:00:00.000Z"}}}

    skipped = await connect(source).pull(cursor)
    assert audit(skipped) == [
        ("delete", "comment-40001", False),
        ("upsert", "comment-40002", False),
    ]

    imported = await connect(source, restricted_content="import").pull(cursor)
    assert audit(imported) == [
        ("upsert", "comment-40001", True),
        ("upsert", "comment-40002", False),
    ]


async def test_a_page_that_stops_being_restricted_is_imported_again_without_the_mark():
    source = confluence([page(2, "2026-03-01T10:00:00.000Z")])
    cursor = {"spaces": {"DOCS": {"content": "2026-02-01T10:00:00.000Z"}}}
    result = await connect(source, restricted_content="import", comments=False).pull(cursor)
    assert audit(result) == [("upsert", "30002", False)]
