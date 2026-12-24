import pytest
from youtrack_fakes import comment, connect, issue, limited, youtrack


def source():
    return youtrack(
        [issue(1), issue(2, visibility=limited())],
        {"2-abc1": [comment(1), comment(2, visibility=limited())], "2-abc2": [comment(3)]},
    )


async def test_limited_content_is_removed_by_default():
    result = await connect(source()).pull()
    assert [item.external_id for item in result.upserts] == ["2-abc1", "2-abc1#comment-4-1"]
    assert result.deletes == ["2-abc1#comment-4-2", "2-abc2"]


async def test_limited_content_can_be_imported_with_the_mark():
    result = await connect(source(), restricted_content="import").pull()
    assert [(item.external_id, item.restricted) for item in result.upserts] == [
        ("2-abc1", False),
        ("2-abc1#comment-4-1", False),
        ("2-abc1#comment-4-2", True),
        ("2-abc2", True),
        ("2-abc2#comment-4-3", True),
    ]
    assert result.deletes == []


@pytest.mark.parametrize(
    "visibility",
    [{"permittedUsers": [{"id": "1-1"}]}, {"$type": "LimitedVisibility"}],
)
async def test_either_sign_of_a_limit_is_enough(visibility):
    result = await connect(youtrack([issue(1, visibility=visibility)])).pull()
    assert result.deletes == ["2-abc1"]


async def test_a_comment_of_an_issue_limited_while_it_is_read_is_removed():
    since = comment(1, issue={"id": "2-abc1", "visibility": limited()})
    result = await connect(youtrack([issue(1)], {"2-abc1": [since]})).pull()
    assert result.deletes == ["2-abc1#comment-4-1"]
