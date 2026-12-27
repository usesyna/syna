"""What an open link or a public site serves holds what was opened, and nothing beside it.

The company of these tests has a word of its own in every place that is not opened: a property no
view shows, a row every view leaves out, a page that is only referred to. Whoever reads
the link walks everything it lists and everything it does not."""

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient, Response

from syna.config import get_settings
from syna.sharing.limits import public_limiter

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, option_id
from .test_comments import open_thread, text
from .test_sharing import allow, attachment_url, image, link_to, page, paragraph, person, store, t
from .test_sharing import publish as publish_link
from .test_sharing import upload as upload_file
from .test_sites import publish as publish_site

SITE = "/public/sites/handbook"


@pytest.fixture(autouse=True)
def _fresh_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    public_limiter.clear()
    yield
    public_limiter.clear()


async def _views(world: World, database: dict, columns: list[dict], **config: Any) -> None:
    """The first view shows ``columns`` and what is open; a board hides the group of the rest."""
    client = world.editor.client
    current = (await client.get(f"/databases/{database['id']}")).json()
    [first] = current["views"]
    shown = {"visible_properties": ["title", *(prop["id"] for prop in columns)]}
    changed = await client.patch(
        f"/database-views/{first['id']}",
        json={
            "filter_revision": first["filter_revision"],
            "schema_version": current["schema_version"],
            "config": {**shown, "filter": config["filter"]},
        },
    )
    assert changed.status_code == 200, changed.text
    board = await client.post(
        f"/databases/{database['id']}/views",
        json={
            "name": "OpenBoard",
            "layout": "board",
            "config": {**shown, "group_by": config["group"], "hidden_groups": config["hidden"]},
        },
    )
    assert board.status_code == 201, board.text


async def _company(world: World) -> dict[str, Any]:
    """The opened page, and by name the ids of what is open and of what is not."""
    await allow(world)
    editor, general = world.editor, world.general
    files = {
        name: await upload_file(editor, general, 0, name=f"{name}.png")
        for name in ("OpenFile", "LooseFile", "PropertyFile", "FilteredFile", "InsideFile")
    }
    files["ClosedFile"] = await upload_file(editor, general, 10, name="ClosedFile.png")
    home = await page(editor, general, "OpenHome", level_rank=0)
    closed = await page(editor, general, "ClosedPage", level_rank=10)
    await store(
        closed["id"], paragraph(t("ClosedText")), image(attachment_url(files["ClosedFile"]))
    )

    outside = await create_database(editor, general, "ClosedDatabase", level_rank=10)
    outside_notes = await add_property(editor, outside, "ClosedColumn", "text")
    outside_row = await create_row(
        editor, outside, "ClosedRow", values={outside_notes["id"]: "ClosedValue"}
    )

    tasks = await create_database(editor, general, "OpenTasks", parent_id=home["id"])
    stage = await add_property(
        editor, tasks, "OpenStage", "select", options=[{"name": "OpenOption"}, {"name": "Later"}]
    )
    notes = await add_property(editor, tasks, "OpenNotes", "text")
    unseen = await add_property(editor, tasks, "UnseenColumn", "text")
    who = await add_property(editor, tasks, "OpenPeople", "person")
    mail = await add_property(editor, tasks, "OpenMail", "email")
    papers = await add_property(editor, tasks, "OpenPapers", "files")
    related = await add_property(
        editor, tasks, "ClosedRelation", "relation", database_id=outside["id"]
    )
    blocks = await add_property(editor, tasks, "OpenBlocks", "relation", database_id=tasks["id"])
    rollup = {
        name: await add_property(
            editor,
            tasks,
            name,
            "rollup",
            relation_property_id=relation["id"],
            target_property_id=target,
            function="show_original",
        )
        for name, relation, target in (
            ("OpenOutside", related, outside_notes["id"]),
            ("OpenInside", blocks, unseen["id"]),
            ("OpenTitles", blocks, "title"),
        )
    }
    formula = await add_property(
        editor, tasks, "OpenFormula", "formula", expression='prop("UnseenColumn")'
    )
    opened, later = option_id(stage, "OpenOption"), option_id(stage, "Later")
    filtered = await create_row(
        editor,
        tasks,
        "FilteredRow",
        values={stage["id"]: later, notes["id"]: "FilteredNote", unseen["id"]: "FilteredUnseen"},
    )
    inside = await page(editor, general, "FilteredChild", parent_id=filtered["id"])
    await store(
        filtered["id"], paragraph(t("FilteredText")), image(attachment_url(files["FilteredFile"]))
    )
    await store(
        inside["id"], paragraph(t("InsideText")), image(attachment_url(files["InsideFile"]))
    )
    high = await create_row(
        editor, tasks, "HighRow", level_rank=10, values={stage["id"]: opened, notes["id"]: "High"}
    )
    row = await create_row(
        editor,
        tasks,
        "OpenRow",
        values={
            stage["id"]: opened,
            notes["id"]: "OpenNote",
            unseen["id"]: "UnseenValue",
            who["id"]: [str(editor.id)],
            mail["id"]: "somebody@private.example",
            papers["id"]: [files["PropertyFile"]],
            related["id"]: [outside_row["id"]],
            blocks["id"]: [filtered["id"], high["id"]],
        },
    )
    await store(row["id"], paragraph(t("OpenRowText"), link_to(filtered["id"])))
    await store(
        home["id"],
        paragraph(t("OpenText"), person(editor), *(link_to(x["id"]) for x in (closed, filtered))),
        image(attachment_url(files["OpenFile"])),
        image(attachment_url(files["ClosedFile"])),
    )
    await open_thread(editor, home["id"], text("CommentText"))
    await _views(
        world,
        tasks,
        [stage, notes, who, mail, papers, related, blocks, *rollup.values(), formula],
        filter={"property": stage["id"], "operator": "equals", "value": opened},
        group=stage["id"],
        hidden=[later],
    )
    return {
        "home": home["id"],
        "open": {home["id"], tasks["id"], row["id"]},
        "closed": {x["id"] for x in (closed, outside, outside_row, filtered, inside, high)},
        "files": files,
        "person": (await editor.client.patch("/auth/me", json={"name": "Quintilia"})).json()[
            "user"
        ],
    }


# In what is served: the test would pass on an empty answer.
SHOWN = ("OpenHome", "OpenText", "OpenTasks", "OpenRow", "OpenRowText", "OpenNote", "OpenOption")
SHOWN += ("OpenBoard", "OpenPeople", "OpenFormula")
# Of what is not opened: names, values, texts, people.
UNSEEN = ("Closed", "Unseen", "Filtered", "Inside", "HighRow", "Later", "Comment")
UNSEEN += ("somebody@", "Loose", "PropertyFile")


def _holds_only_what_is_open(company: dict[str, Any], answers: list[Response]) -> None:
    for answer in answers:
        assert answer.status_code == 200, f"{answer.url} {answer.text}"
    told = "\n".join(json.dumps(answer.json()) for answer in answers)
    assert [word for word in SHOWN if word not in told] == []
    # A column with an open name may still be called "OpenInside" or "OpenOutside".
    told = told.replace("OpenInside", "").replace("OpenOutside", "")
    assert [word for word in UNSEEN if word in told] == []
    person = company["person"]
    people = (person["id"], person["email"], person["name"])
    ids = [*company["closed"], *(i for n, i in company["files"].items() if n != "OpenFile")]
    assert [value for value in (*people, *ids) if value in told] == []


async def _only_the_open_file(client: AsyncClient, base: str, files: dict[str, str]) -> None:
    served = {
        name: (await client.get(f"{base}/attachments/{key}")).status_code
        for name, key in files.items()
    }
    assert served == {name: 200 if name == "OpenFile" else 404 for name in files}


async def test_a_link_serves_only_what_was_opened(world: World, api: Api) -> None:
    company = await _company(world)
    published = await publish_link(
        world.editor, company["home"], include_subpages=True, database_values=True
    )
    client = api.client()
    base = f"/public/shares/{published['link']['token']}"
    root = await client.get(base)
    listed = {node["id"] for node in root.json()["pages"]}
    assert listed == company["open"]
    answers = [root]
    for key in listed:
        answers.append(await client.get(f"{base}/pages/{key}"))
        for view in answers[-1].json()["views"] or []:
            answers.append(await client.get(f"{base}/pages/{key}/views/{view['id']}"))
    assert len(answers) == 6
    _holds_only_what_is_open(company, answers)

    unknown = await client.get(f"{base}/pages/{uuid.uuid4()}")
    for key in company["closed"]:
        refused = await client.get(f"{base}/pages/{key}")
        assert (refused.status_code, refused.json()) == (404, unknown.json())
    await _only_the_open_file(client, base, company["files"])
    # Asking for a file of a row left out does not take it out of what was confirmed.
    link = (await world.editor.client.get(f"/pages/{company['home']}/public-link")).json()["link"]
    assert link["status"] == "active"


async def test_a_site_serves_only_what_was_opened(world: World, api: Api) -> None:
    company = await _company(world)
    await publish_site(world, root_id=company["home"])
    client = api.client()
    root = await client.get(SITE)
    listed = {node["id"] for node in root.json()["nodes"]}
    assert listed == company["open"]
    answers = [root, *[await client.get(f"{SITE}/items/{key}") for key in listed]]
    _holds_only_what_is_open(company, answers)

    unknown = await client.get(f"{SITE}/items/{uuid.uuid4()}")
    for key in company["closed"]:
        refused = await client.get(f"{SITE}/items/{key}")
        assert (refused.status_code, refused.json()) == (404, unknown.json())
    await _only_the_open_file(client, SITE, company["files"])

    async def found(text: str) -> set[str]:
        response = await client.get(f"{SITE}/search", params={"q": text})
        assert response.status_code == 200, response.text
        return {result["id"] for result in response.json()}

    assert await found("OpenRowText")
    person = company["person"]
    words = ("ClosedPage", "ClosedValue", "ClosedRelation", "UnseenValue", "UnseenColumn")
    words += ("FilteredRow", "FilteredNote", "InsideText", "HighRow", "Later", "CommentText")
    for word in (*words, "somebody@private.example", person["name"], person["email"]):
        assert await found(word) == set(), word
