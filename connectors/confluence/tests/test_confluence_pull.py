from datetime import UTC, datetime

import pytest
from confluence_fakes import (
    API,
    SEARCH,
    SECRETS,
    V2,
    ancestor,
    comment,
    confluence,
    connect,
    cqls,
    page,
    page_id,
)
from syna_connector_sdk import (
    AuthenticationError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
)
from syna_connector_sdk.testing import MockSource

PAGES = 'space = "DOCS" AND type = page'
COMMENTS = 'space = "DOCS" AND type = comment'
ORDER = " ORDER BY lastmodified ASC"


async def test_first_sync_imports_pages_and_their_comments():
    source = confluence(
        [
            page(
                1,
                "2026-02-01T10:00:00.000Z",
                ancestors=[ancestor(8), ancestor(9)],
                labels=("runbook", "ops"),
            ),
            page(2, "2026-02-02T10:30:00.000+0100", labels=()),
        ],
        [comment(1, on=1, when="2026-02-03T08:00:00.000Z")],
    )
    run = connect(source)
    result = await run.pull()

    first, second, remark = result.upserts
    assert first.external_id == "30001"
    assert first.type == "document"
    assert first.title == "Page 1"
    assert first.body == "Body 1"
    assert first.url == "https://acme.atlassian.net/wiki/spaces/DOCS/pages/30001/Page+1"
    assert (first.author.name, first.author.external_id) == ("Ada Lovelace", "557058:ada")
    assert first.created_at == datetime(2026, 1, 1, 9, tzinfo=UTC)
    assert first.updated_at == datetime(2026, 2, 1, 10, tzinfo=UTC)
    assert first.labels == ("runbook", "ops")
    assert first.restricted is False
    assert first.metadata == {
        "kind": "page",
        "space": "DOCS",
        "space_name": "Documentation",
        "ancestors": ["Page 8", "Page 9"],
        "parent_id": "30009",
        "last_modified_by": "Grace Hopper",
        "version": 3,
    }
    assert second.labels == ()
    assert second.updated_at == datetime(2026, 2, 2, 9, 30, tzinfo=UTC)

    assert remark.external_id == "comment-40001"
    assert remark.type == "comment"
    assert remark.title is None
    assert remark.body == "Comment 1"
    assert remark.parent_external_id == "30001"
    assert remark.url == (
        "https://acme.atlassian.net/wiki/spaces/DOCS/pages/30001/Page+1?focusedCommentId=40001"
    )
    assert remark.author.name == "Grace Hopper"
    assert remark.metadata == {"space": "DOCS", "page": "Page 1", "location": "footer"}

    assert cqls(source) == [f"{PAGES}{ORDER}", f"{COMMENTS}{ORDER}"]
    assert result.cursor == {
        "spaces": {
            "DOCS": {"content": "2026-02-02T09:30:00.000Z", "comments": "2026-02-03T08:00:00.000Z"}
        }
    }
    # A full sync lists no trash: what it does not read is removed.
    assert not [r for r in source.requests if r.url.path.startswith("/wiki/api/v2")]
    run.assert_no_secret_leaked(result)


async def test_a_page_whose_parent_is_a_folder_has_no_parent_page():
    source = confluence([page(1, ancestors=[ancestor(9), ancestor(8, "folder")])])
    source.add("GET", f"{API}/content/30008/restriction/byOperation/read", status=404)
    result = await connect(source, comments=False).pull()
    assert "parent_id" not in result.upserts[0].metadata
    assert result.upserts[0].metadata["ancestors"] == ["Page 9", "Page 8"]


async def test_every_page_of_results_is_read_with_a_checkpoint_each():
    source = confluence(
        [[page(1, "2026-02-01T10:00:00.000Z")], [page(2, "2026-02-02T10:00:00.000Z")], []],
        [],
    )
    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == ["30001", "30002"]
    assert result.checkpoints[:2] == [
        {"spaces": {"DOCS": {"content": "2026-02-01T10:00:00.000Z"}}},
        {"spaces": {"DOCS": {"content": "2026-02-02T10:00:00.000Z"}}},
    ]
    assert [r.url.params.get("cursor") for r in source.requests if r.url.path.endswith("search")][
        :3
    ] == [
        None,
        "1",
        "2",
    ]
    assert dict(source.requests[1].url.params)["limit"] == "50"


async def test_next_sync_starts_before_the_newest_change_it_has_seen():
    source = confluence([page(2, "2026-02-05T10:00:00.000Z")], [], time_zone="Europe/Rome")
    cursor = {"spaces": {"DOCS": {"content": "2026-02-02T09:30:59.000Z"}}}
    result = await connect(source).pull(cursor)

    # 09:30 UTC is 10:30 in Rome; ten minutes earlier covers a lagging search index, and CQL
    # compares by the minute in the time zone of the account.
    assert cqls(source)[0] == f'{PAGES} AND lastmodified >= "2026-02-02 10:20"{ORDER}'
    assert [item.external_id for item in result.upserts] == ["30002"]
    assert result.cursor["spaces"]["DOCS"]["content"] == "2026-02-05T10:00:00.000Z"


async def test_a_sync_without_changes_keeps_its_position():
    source = confluence([], [])
    cursor = {
        "spaces": {
            "DOCS": {"content": "2026-02-02T09:30:00.000Z", "comments": "2026-02-02T09:31:00.000Z"}
        }
    }
    result = await connect(source).pull(cursor)
    assert result.upserts == []
    assert result.cursor == cursor


async def test_resume_after_a_checkpoint_continues_from_its_cursor():
    source = confluence([[page(1, "2026-03-01T01:40:00.000Z")], [page(2)]])
    source.add("GET", SEARCH, params={"cursor": "1"}, status=500)
    run = connect(source, comments=False)
    interrupted = await run.pull(raise_errors=False)
    assert isinstance(interrupted.error, TransientError)
    assert [item.external_id for item in interrupted.upserts] == ["30001"]
    assert interrupted.cursor == {"spaces": {"DOCS": {"content": "2026-03-01T01:40:00.000Z"}}}

    resumed_source = confluence(
        [page(1, "2026-03-01T01:40:00.000Z"), page(2, "2026-03-01T01:41:00.000Z")]
    )
    resumed = await connect(resumed_source, comments=False).pull(interrupted.cursor)
    assert cqls(resumed_source) == [f'{PAGES} AND lastmodified >= "2026-03-01 01:30"{ORDER}']
    assert [item.external_id for item in resumed.upserts] == ["30001", "30002"]


async def test_each_space_keeps_its_own_cursor():
    source = confluence()
    docs = f'space = "DOCS" AND type = page AND lastmodified >= "2026-01-14 23:50"{ORDER}'
    ops = f'space = "OPS" AND type = page{ORDER}'
    for cql, results in (
        (docs, [page(1, "2026-02-01T10:00:00.000Z")]),
        (ops, [page(2, "2026-04-01T10:00:00.000Z", space="OPS")]),
    ):
        source.add("GET", SEARCH, params={"cql": cql}, json={"results": results, "_links": {}})
    cursor = {"spaces": {"DOCS": {"content": "2026-01-15T00:00:00.000Z"}}}
    result = await connect(source, spaces=["DOCS", "OPS"], comments=False).pull(cursor)

    assert cqls(source) == [docs, ops]
    assert [item.external_id for item in result.upserts] == ["30001", "30002"]
    assert result.cursor == {
        "spaces": {
            "DOCS": {"content": "2026-02-01T10:00:00.000Z"},
            "OPS": {"content": "2026-04-01T10:00:00.000Z"},
        }
    }


async def test_start_date_bounds_the_first_sync_only():
    source = confluence([page(1, "2026-02-01T10:00:00.000Z")])
    result = await connect(source, start_date="2026-01-01", comments=False).pull()
    assert cqls(source) == [f'{PAGES} AND lastmodified >= "2026-01-01"{ORDER}']

    again = confluence([])
    await connect(again, start_date="2026-01-01", comments=False).pull(result.cursor)
    assert cqls(again) == [f'{PAGES} AND lastmodified >= "2026-02-01 09:50"{ORDER}']


async def test_pages_in_the_trash_are_removed_by_an_incremental_sync():
    source = confluence([], [], trashed=[3, 4])
    cursor = {"spaces": {"DOCS": {"content": "2026-02-02T09:30:00.000Z"}}}
    result = await connect(source).pull(cursor)
    assert result.deletes == ["30003", "30004"]
    trash = [r for r in source.requests if r.url.path.endswith("/pages") and "v2" in r.url.path]
    assert dict(trash[0].url.params) == {"status": "trashed", "limit": "250"}
    assert [r.url.path for r in source.requests if "spaces" in r.url.path] == [
        "/wiki/api/v2/spaces",
        "/wiki/api/v2/spaces/100/pages",
    ]


async def test_the_trash_listing_is_followed_page_by_page():
    source = confluence([], [])
    source.add(
        "GET",
        f"{V2}/spaces/100/pages",
        params={"status": "trashed", "limit": 250},
        json={
            "results": [{"id": "30003"}],
            "_links": {"next": "/wiki/api/v2/spaces/100/pages?status=trashed&cursor=n2"},
        },
    )
    source.add(
        "GET",
        f"{V2}/spaces/100/pages",
        params={"status": "trashed", "cursor": "n2"},
        json={"results": [{"id": "30004"}]},
    )
    cursor = {"spaces": {"DOCS": {"content": "2026-02-02T09:30:00.000Z"}}}
    result = await connect(source, comments=False).pull(cursor)
    assert result.deletes == ["30003", "30004"]


async def test_blog_posts_are_imported_on_request():
    blog = page(5, kind="blogpost", title="Release notes")
    source = confluence([page(1), blog], [comment(2, on=5, container_kind="blogpost")])
    source.add("GET", f"{API}/content/30005", json=blog)
    result = await connect(source, blog_posts=True).pull()
    assert cqls(source)[0] == f'space = "DOCS" AND type in (page, blogpost){ORDER}'
    posted = result.upserts[1]
    assert (posted.external_id, posted.title, posted.type) == ("30005", "Release notes", "document")
    assert posted.metadata["kind"] == "blogpost"
    assert result.upserts[2].parent_external_id == "30005"


async def test_blog_posts_are_left_out_by_default():
    blog = page(5, kind="blogpost")
    source = confluence([page(1), blog], [comment(2, on=5, container_kind="blogpost")])
    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == ["30001"]


async def test_blog_post_trash_is_listed_when_blog_posts_are_imported():
    source = confluence([], [])
    source.add(
        "GET",
        f"{V2}/spaces/100/blogposts",
        params={"status": "trashed", "limit": 250},
        json={"results": [{"id": "30077"}]},
    )
    cursor = {"spaces": {"DOCS": {"content": "2026-02-02T09:30:00.000Z"}}}
    result = await connect(source, blog_posts=True, comments=False).pull(cursor)
    assert result.deletes == ["30077"]


async def test_comments_can_be_left_out():
    source = confluence([page(1)], [comment(1)])
    result = await connect(source, comments=False).pull()
    assert [item.type for item in result.upserts] == ["document"]
    assert cqls(source) == [f"{PAGES}{ORDER}"]


async def test_inline_comments_keep_the_passage_they_are_about():
    inline = comment(
        2,
        body="<p>Reword this</p>",
        extensions={
            "location": "inline",
            "inlineProperties": {"originalSelection": "the first line\nand the second"},
            "resolution": {"status": "resolved"},
        },
    )
    reply = comment(3, ancestors=[{"id": "40002", "type": "comment"}])
    source = confluence([page(1)], [inline, reply])
    result = await connect(source).pull()
    _, quoted, replied = result.upserts
    assert quoted.body == "> the first line\n> and the second\n\nReword this"
    assert quoted.metadata == {
        "space": "DOCS",
        "page": "Page 1",
        "location": "inline",
        "resolution": "resolved",
    }
    assert replied.metadata["reply_to"] == "comment-40002"
    assert replied.parent_external_id == "30001"


async def test_a_comment_on_a_page_not_read_in_this_sync_reads_the_page():
    source = confluence([], [comment(1, on=7)])
    source.add("GET", f"{API}/content/30007", json=page(7))
    cursor = {"spaces": {"DOCS": {"comments": "2026-02-02T09:30:00.000Z"}}}
    result = await connect(source).pull(cursor)
    assert [item.external_id for item in result.upserts] == ["comment-40001"]
    assert result.upserts[0].parent_external_id == "30007"
    assert result.upserts[0].url.endswith("/pages/30007/Page+7?focusedCommentId=40001")


async def test_a_comment_on_a_page_that_is_gone_is_removed():
    source = confluence([], [comment(1, on=7), comment(2, on=7)])
    source.add("GET", f"{API}/content/30007", status=404)
    result = await connect(source).pull(
        {"spaces": {"DOCS": {"comments": "2026-01-01T00:00:00.000Z"}}}
    )
    assert result.upserts == []
    assert result.deletes == ["comment-40001", "comment-40002"]
    # The page is looked up once, not for every comment.
    assert [r.url.path for r in source.requests].count("/wiki/rest/api/content/30007") == 1


async def test_comments_of_other_content_are_ignored():
    odd = comment(1)
    odd["container"] = {"id": "5", "type": "whiteboard"}
    source = confluence([page(1)], [odd, comment(2)])
    result = await connect(source).pull()
    assert [item.external_id for item in result.upserts] == ["30001", "comment-40002"]


async def test_pages_that_left_the_connection_are_removed():
    # The search of a space can return a page that was moved out in the meantime.
    source = confluence([page(1, status="trashed"), page(2, space="ELSEWHERE"), page(3)])
    result = await connect(source, comments=False).pull()
    assert result.deletes == ["30001", "30002"]
    assert [item.external_id for item in result.upserts] == ["30003"]


async def test_other_kinds_of_content_are_ignored():
    source = confluence([page(1), page(2, kind="whiteboard")])
    result = await connect(source, comments=False).pull()
    assert [item.external_id for item in result.upserts] == ["30001"]


async def test_mentions_are_written_with_the_name_of_the_person():
    mention = (
        '<p>cc <ac:link><ri:user ri:account-id="abc"/></ac:link> and '
        '<ac:link><ri:user ri:account-id="zzz"/></ac:link></p>'
    )
    source = confluence(
        [page(1, body=mention), page(2, body=mention)],
        [comment(1, body='<p><ac:link><ri:user ri:account-id="abc"/></ac:link> thanks</p>')],
    )
    source.add(
        "GET",
        f"{API}/user/bulk",
        json={"results": [{"accountId": "abc", "displayName": "Ada Lovelace"}]},
    )
    result = await connect(source).pull()
    assert [item.body for item in result.upserts] == [
        "cc @Ada Lovelace and @someone",
        "cc @Ada Lovelace and @someone",
        "@Ada Lovelace thanks",
    ]
    lookups = [r for r in source.requests if r.url.path.endswith("/user/bulk")]
    # Each account is asked for once in a sync, however often it is mentioned.
    assert len(lookups) == 1
    assert sorted(lookups[0].url.params.get_list("accountId")) == ["abc", "zzz"]


async def test_mentions_without_a_user_directory_are_still_readable():
    mention = '<p><ac:link><ri:user ri:account-id="abc"/></ac:link></p>'
    source = confluence([page(1, body=mention)])
    source.add("GET", f"{API}/user/bulk", status=404)
    result = await connect(source, comments=False).pull()
    assert result.upserts[0].body == "@someone"


async def test_a_space_the_account_cannot_read_does_not_block_the_others():
    source = confluence([page(1, space="OPS", when="2026-02-01T10:00:00.000Z")])
    source.add("GET", SEARCH, params={"cql": f'space = "DOCS" AND type = page{ORDER}'}, status=400)
    run = connect(source, spaces=["DOCS", "OPS"], comments=False)
    result = await run.pull(raise_errors=False)
    assert [item.external_id for item in result.upserts] == ["30001"]
    assert isinstance(result.error, PermissionLostError)
    assert result.error.message == "The account cannot read the space DOCS."
    assert result.cursor == {"spaces": {"DOCS": {}, "OPS": {"content": "2026-02-01T10:00:00.000Z"}}}


async def test_a_space_without_configuration_imports_nothing():
    source = confluence([page(1)])
    result = await connect(source, spaces=[]).pull()
    assert result.events == []
    assert source.requests == []


async def test_rejected_credentials_stop_the_sync_with_an_explanation():
    source = MockSource()
    source.add("GET", f"{API}/user/current", status=401)
    with pytest.raises(AuthenticationError) as raised:
        await connect(source).pull()
    assert "API token" in raised.value.message
    assert "id.atlassian.com" in raised.value.fix


async def test_missing_permission_is_reported():
    source = confluence()
    source.add("GET", SEARCH, status=403, text="Forbidden")
    with pytest.raises(PermissionLostError):
        await connect(source).pull()


async def test_a_short_rate_limit_is_waited_out():
    source = confluence([page(1)])
    source.add(
        "GET", SEARCH, params={"cql": f"{PAGES}{ORDER}"}, status=429, headers={"Retry-After": "7"}
    )
    source.add(
        "GET", SEARCH, params={"cql": f"{PAGES}{ORDER}"}, json={"results": [page(1)], "_links": {}}
    )
    run = connect(source, comments=False)
    result = await run.pull()
    assert len(result.upserts) == 1
    assert run.sleeps == [7.0]


async def test_a_long_rate_limit_hands_back_to_the_engine_with_the_delay():
    source = confluence()
    source.add("GET", SEARCH, status=429, headers={"Retry-After": "300"})
    with pytest.raises(RateLimitedError) as raised:
        await connect(source).pull()
    assert raised.value.retry_after == 300


async def test_a_server_error_is_retried_then_reported():
    source = confluence([page(1)])
    source.add("GET", SEARCH, params={"cql": f"{PAGES}{ORDER}"}, status=503)
    source.add(
        "GET", SEARCH, params={"cql": f"{PAGES}{ORDER}"}, json={"results": [page(1)], "_links": {}}
    )
    run = connect(source, comments=False)
    assert len((await run.pull()).upserts) == 1
    assert len(run.sleeps) == 1

    failing = confluence()
    failing.add("GET", SEARCH, status=502)
    with pytest.raises(TransientError):
        await connect(failing).pull()


async def test_no_secret_appears_anywhere():
    source = confluence([page(1)], [comment(1)])
    run = connect(source)
    result = await run.pull()
    run.assert_no_secret_leaked(result)
    assert SECRETS["email"] not in "".join(str(r.url) for r in source.requests)
    assert page_id(1) == "30001"
