import pytest
from confluence_fakes import (
    API,
    SITE,
    V2,
    body_of,
    comment,
    confluence,
    connect,
    page,
    page_id,
    space,
)
from pydantic import ValidationError
from syna_connector_confluence import AddedComment, ConfluenceConnector, CreatedPage
from syna_connector_confluence.actions import AddCommentInput, CreatePageInput, text_to_storage
from syna_connector_confluence.mapping import content_item
from syna_connector_sdk import (
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    TransientError,
)
from syna_connector_sdk.testing import MockSource, target_finds

PAGES = f"{V2}/pages"
COMMENTS = f"{V2}/footer-comments"


def spaces(*keys: str) -> MockSource:
    source = MockSource()
    source.add(
        "GET",
        f"{V2}/spaces",
        json={"results": [space(key, str(100 + i)) for i, key in enumerate(keys)]},
    )
    return source


def test_actions_are_declared_with_their_schemas():
    create, remark = ConfluenceConnector.actions()
    assert (create.name, remark.name) == ("create_page", "add_comment")
    assert create.describe()["input_schema"]["required"] == ["space", "title"]
    assert remark.describe()["input_schema"]["required"] == ["page", "body"]


def test_plain_text_becomes_storage_paragraphs():
    assert text_to_storage("One\nline two\n\n\nTwo <b> & more") == (
        "<p>One<br />line two</p><p>Two &lt;b&gt; &amp; more</p>"
    )
    assert text_to_storage("   ") == ""


async def test_create_page():
    source = spaces("DOCS")
    source.add(
        "POST",
        PAGES,
        json={
            "id": "30042",
            "title": "Runbook",
            "_links": {
                "webui": "/spaces/DOCS/pages/30042/Runbook",
                "base": "https://acme.atlassian.net/wiki",
            },
        },
    )
    run = connect(source)
    output = await run.action(
        "create_page", {"space": "DOCS", "title": "Runbook", "body": "Restart it.\n\nThen check."}
    )
    assert output == CreatedPage(
        id="30042", url="https://acme.atlassian.net/wiki/spaces/DOCS/pages/30042/Runbook"
    )
    assert body_of(source.requests[-1]) == {
        "spaceId": "100",
        "status": "current",
        "title": "Runbook",
        "body": {"representation": "storage", "value": "<p>Restart it.</p><p>Then check.</p>"},
    }
    run.assert_no_secret_leaked(output)


async def test_create_page_under_a_parent_given_by_id():
    source = spaces("DOCS")
    source.add("POST", PAGES, json={"id": "7", "_links": {}})
    output = await connect(source).action(
        "create_page", {"space": "docs", "title": "Child", "parent": "30009"}
    )
    assert body_of(source.requests[-1])["parentId"] == "30009"
    assert output.url == "https://acme.atlassian.net/wiki/spaces/docs/pages/7"


async def test_create_page_under_a_parent_given_by_title():
    source = spaces("DOCS")
    source.add("GET", PAGES, json={"results": [{"id": "30009", "title": "Handbook"}]})
    source.add("POST", PAGES, json={"id": "7", "_links": {}})
    await connect(source).action(
        "create_page", {"space": "DOCS", "title": "Child", "parent": "Handbook"}
    )
    lookup = next(r for r in source.requests if r.method == "GET" and r.url.path.endswith("/pages"))
    assert dict(lookup.url.params) == {
        "space-id": "100",
        "title": "Handbook",
        "status": "current",
        "limit": "1",
    }
    assert body_of(source.requests[-1])["parentId"] == "30009"


async def test_create_page_with_an_unknown_parent_title():
    source = spaces("DOCS")
    source.add("GET", PAGES, json={"results": []})
    with pytest.raises(ConnectorError, match="no page titled 'Handbook' in the space DOCS"):
        await connect(source).action(
            "create_page", {"space": "DOCS", "title": "Child", "parent": "Handbook"}
        )
    assert not [r for r in source.requests if r.method == "POST"]


async def test_create_page_only_in_the_spaces_of_the_connection():
    source = spaces("DOCS", "HR")
    with pytest.raises(InvalidConfigurationError, match="space HR is not part"):
        await connect(source).action("create_page", {"space": "HR", "title": "Nope"})
    assert source.requests == []


async def test_create_page_in_a_space_the_account_cannot_see():
    with pytest.raises(PermissionLostError, match="cannot create pages in the space DOCS"):
        await connect(spaces()).action("create_page", {"space": "DOCS", "title": "Nope"})


async def test_create_page_without_permission():
    source = spaces("DOCS")
    source.add("POST", PAGES, status=403, text="Forbidden")
    with pytest.raises(PermissionLostError) as raised:
        await connect(source).action("create_page", {"space": "DOCS", "title": "Nope"})
    assert "Add pages permission" in raised.value.fix


async def test_create_page_with_a_title_already_taken():
    source = spaces("DOCS")
    source.add(
        "POST",
        PAGES,
        status=400,
        json={
            "errors": [
                {"status": 400, "title": "A page with this title already exists", "detail": None}
            ]
        },
    )
    with pytest.raises(ConnectorError) as raised:
        await connect(source).action("create_page", {"space": "DOCS", "title": "Runbook"})
    assert raised.value.message == (
        "Confluence did not accept the page: A page with this title already exists."
    )
    assert "title" in raised.value.fix


async def test_create_page_is_never_repeated_after_a_server_error():
    source = spaces("DOCS")
    source.add("POST", PAGES, status=503)
    run = connect(source)
    with pytest.raises(TransientError):
        await run.action("create_page", {"space": "DOCS", "title": "Runbook"})
    assert len([r for r in source.requests if r.method == "POST"]) == 1


async def test_add_comment_to_a_page():
    source = confluence([page(1)])
    source.add("GET", f"{API}/content/30001", json=page(1))
    source.add("POST", COMMENTS, json={"id": "40077"})
    run = connect(source)
    output = await run.action("add_comment", {"page": "30001", "body": "Looks right."})
    assert output == AddedComment(
        id="40077",
        url="https://acme.atlassian.net/wiki/spaces/DOCS/pages/30001/Page+1?focusedCommentId=40077",
    )
    assert body_of(source.requests[-1]) == {
        "pageId": "30001",
        "body": {"representation": "storage", "value": "<p>Looks right.</p>"},
    }


async def test_add_comment_to_a_blog_post():
    blog = page(5, kind="blogpost")
    source = MockSource()
    source.add("GET", f"{API}/content/30005", json=blog)
    source.add("POST", COMMENTS, json={"id": "40078"})
    await connect(source).action("add_comment", {"page": "30005", "body": "Nice."})
    assert body_of(source.requests[-1])["blogPostId"] == "30005"


async def test_add_comment_only_in_the_spaces_of_the_connection():
    source = MockSource()
    source.add("GET", f"{API}/content/30001", json=page(1, space="HR"))
    with pytest.raises(InvalidConfigurationError, match="space HR"):
        await connect(source).action("add_comment", {"page": "30001", "body": "Hi"})


@pytest.mark.parametrize("answer", [404, 403])
async def test_add_comment_to_a_page_that_cannot_be_reached(answer):
    source = MockSource()
    source.add("GET", f"{API}/content/30001", status=answer)
    with pytest.raises(PermissionLostError, match="no page 30001"):
        await connect(source).action("add_comment", {"page": "30001", "body": "Hi"})


async def test_add_comment_to_something_that_is_not_a_page():
    source = MockSource()
    source.add("GET", f"{API}/content/40001", json=comment(1))
    with pytest.raises(PermissionLostError):
        await connect(source).action("add_comment", {"page": "40001", "body": "Hi"})


async def test_add_comment_without_permission():
    source = MockSource()
    source.add("GET", f"{API}/content/30001", json=page(1))
    source.add("POST", COMMENTS, status=403, text="Forbidden")
    with pytest.raises(PermissionLostError) as raised:
        await connect(source).action("add_comment", {"page": "30001", "body": "Hi"})
    assert "Add comments permission" in raised.value.fix


async def test_add_comment_that_confluence_refuses():
    source = MockSource()
    source.add("GET", f"{API}/content/30001", json=page(1))
    source.add("POST", COMMENTS, status=400, json={"message": "Page is archived."})
    with pytest.raises(ConnectorError, match=r"did not accept the comment: Page is archived\."):
        await connect(source).action("add_comment", {"page": "30001", "body": "Hi"})


def test_inputs_are_validated():
    from syna_connector_confluence import AddCommentInput, CreatePageInput

    for data in ({"space": "DOCS", "title": ""}, {"space": "no way", "title": "x"}):
        with pytest.raises(ValidationError):
            CreatePageInput(**data)
    for data in ({"page": "abc", "body": "x"}, {"page": "1", "body": ""}):
        with pytest.raises(ValidationError):
            AddCommentInput(**data)


def test_comments_and_child_pages_name_the_imported_page_they_go_to():
    actions = {spec.name: spec for spec in ConfluenceConnector.actions()}
    imported = content_item(SITE, page(3), {})
    elsewhere = content_item(SITE, page(3, space="OPS"), {})

    def finds(name, payload):
        return [target_finds(t, imported) for t in actions[name].targets(payload)]

    assert finds("add_comment", AddCommentInput(page=page_id(3), body="Hi")) == [True]
    assert finds("add_comment", AddCommentInput(page=page_id(4), body="Hi")) == [False]
    by_id = CreatePageInput(space="DOCS", title="Child", parent=page_id(3))
    assert finds("create_page", by_id) == [True]
    by_title = CreatePageInput(space="DOCS", title="Child", parent="page 3")
    assert finds("create_page", by_title) == [True]
    (target,) = actions["create_page"].targets(by_title)
    assert not target_finds(target, elsewhere)
    assert actions["create_page"].targets(CreatePageInput(space="DOCS", title="Top")) == ()
