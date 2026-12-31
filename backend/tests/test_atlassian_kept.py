"""What people do with the pages an import kept for some: sharing, moving, copying, leaving.

A page kept for fewer people than the page it is in is something Syna never makes by itself, so
each of these has to hold for it too: nobody reads more than before unless somebody who may
says so, and who loses a page loses what is in it.
"""

import pytest

from .atlassian_api import act, at_work, bring_in, id_of, read
from .atlassian_support import FakeConfluence
from .conftest import Actor
from .search_support import run_jobs

ALL = {"anna": "owner", "aldo": "admin", "bruno": "editor", "vera": "viewer"}


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    with at_work(monkeypatch, tmp_path):
        yield


@pytest.fixture
async def kept(world, db) -> dict[str, str]:
    """A space the owner of the workspace did not read; in it a page for two of the three who
    did, with a page and a file inside, one for another two, and one for everybody of it."""
    wiki = FakeConfluence()
    for name, role in ALL.items():
        wiki.user(name, email=f"{role}@example.com")
    wiki.group("staff", "aldo", "bruno", "vera")
    space = wiki.space("HR", view=["group:staff"], edit=["user:bruno"])
    ids = {"home": (home := wiki.page(space, "Home", "<p>hello</p>", by="bruno"))}
    wiki.home(space, home)
    ids["pay"] = pay = wiki.page(space, "Pay", "<p>figures</p>", by="bruno", parent=home)
    wiki.restrict(pay, "view", "user:bruno", "user:vera")
    ids["detail"] = wiki.page(space, "Detail", "<p>more</p>", by="bruno", parent=pay)
    file = wiki.attach(pay, "pay.txt", b"figures", by="bruno")
    ids["hiring"] = wiki.page(space, "Hiring", "<p>names</p>", by="bruno", parent=home)
    wiki.restrict(ids["hiring"], "view", "user:bruno", "user:aldo")
    ids["rules"] = wiki.page(space, "Rules", "<p>rules</p>", by="bruno", parent=home)
    # Who shares a tree of pages may read every level.
    for actor in (world.editor, world.admin):
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{actor.id}", json={"clearance_rank": 30}
        )
        assert response.status_code == 200, response.text
    at = {space: {"name": "HR", "level_rank": 0}}
    found = await bring_in(world.owner, world.acme, wiki.zip(), places=at)
    here = {name: await id_of(db, found, "page", id) for name, id in ids.items()}
    return {**here, "file": await id_of(db, found, "attachment", file)}


async def readers(world, page_id: str) -> set[str]:
    found = set()
    for role in ALL.values():
        response = await getattr(world, role).client.get(f"/pages/{page_id}")
        assert response.status_code in (200, 404)
        found |= {role} if response.is_success else set()
    return found


async def share(actor: Actor, page_id: str, *people: Actor, status: int = 200) -> dict:
    response = await actor.client.put(
        f"/pages/{page_id}/privacy",
        json={
            "mode": "members",
            "preview_token": None,
            "confirm": True,
            "member_ids": [str(one.id) for one in people],
        },
    )
    assert response.status_code == status, response.text
    return response.json()


async def test_a_narrower_page_is_shared_inside_the_one_above(world, kept):
    """With others who read the page it is in, and never with who does not. Its files follow."""
    assert await readers(world, kept["home"]) == {"admin", "editor", "viewer"}
    assert await readers(world, kept["pay"]) == {"editor", "viewer"}
    url = f"/attachments/{kept['file']}/content"
    assert (await world.viewer.client.get(url)).status_code == 200
    assert (await world.admin.client.get(url)).status_code == 404
    await share(world.editor, kept["pay"], world.owner, status=409)
    opened = await world.editor.client.put(
        f"/pages/{kept['pay']}/privacy",
        json={"mode": "project", "preview_token": None, "confirm": False, "member_ids": []},
    )
    assert opened.status_code == 409, opened.text
    assert await readers(world, kept["pay"]) == {"editor", "viewer"}

    await share(world.editor, kept["pay"], world.admin)
    await run_jobs()
    for page in ("pay", "detail"):
        assert await readers(world, kept[page]) == {"admin", "editor"}
    assert (await world.viewer.client.get(url)).status_code == 404
    assert (await world.admin.client.get(url)).status_code == 200
    # The others of the space are as they were.
    assert await readers(world, kept["hiring"]) == {"admin", "editor"}
    assert await readers(world, kept["rules"]) == {"admin", "editor", "viewer"}


async def test_who_loses_a_page_loses_what_is_in_it(world, kept):
    await share(world.editor, kept["home"], world.viewer)
    await run_jobs()
    assert await readers(world, kept["home"]) == {"editor", "viewer"}
    assert await readers(world, kept["rules"]) == {"editor", "viewer"}
    assert await readers(world, kept["pay"]) == {"editor", "viewer"}
    # It was for the admin too, who does not read where it is any more.
    assert await readers(world, kept["hiring"]) == {"editor"}


async def test_a_narrower_page_moves_where_all_its_readers_read(world, kept):
    async def move(name: str, parent: str) -> int:
        response = await world.editor.client.post(
            f"/pages/{kept[name]}/move", json={"parent_id": kept[parent]}
        )
        return response.status_code

    before = {name: await readers(world, kept[name]) for name in kept if name != "file"}
    assert await move("pay", "rules") == 200
    # Not all who read this one read that one, and the other way round.
    assert await move("pay", "hiring") == 409
    assert await move("rules", "pay") == 409
    await run_jobs()
    assert {name: await readers(world, kept[name]) for name in before} == before


async def test_a_copy_is_for_nobody_else(world, kept):
    response = await world.editor.client.post(f"/pages/{kept['pay']}/duplicate", json={})
    if response.is_success:
        assert await readers(world, response.json()["id"]) <= {"editor", "viewer"}
    else:
        assert response.status_code == 409, response.text
    assert await readers(world, kept["pay"]) == {"editor", "viewer"}


async def test_who_may_share_leaves_and_the_others_still_read(world, kept):
    """What came from there was never of one person alone."""
    privacy = await world.viewer.client.get(f"/pages/{kept['pay']}/privacy")
    assert privacy.status_code == 200, privacy.text
    gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert gone.is_success, gone.text
    await run_jobs()
    for page, left in (("home", {"admin", "viewer"}), ("pay", {"viewer"}), ("hiring", {"admin"})):
        assert await readers(world, kept[page]) - {"editor"} == left
    # The admin may share it now, with who reads the page it is in.
    await share(world.admin, kept["hiring"], world.viewer)
    assert await readers(world, kept["hiring"]) == {"admin", "viewer"}


async def test_who_it_was_kept_for_is_told_until_somebody_chooses(world, kept):
    """The names of there are for who reads the page, and go once somebody of here says who
    reads it."""
    response = await world.viewer.client.get(f"/pages/{kept['home']}/privacy")
    assert "staff" in str(response.json()["origin"])
    assert (await world.owner.client.get(f"/pages/{kept['home']}/privacy")).status_code == 404
    await share(world.editor, kept["home"], world.viewer)
    response = await world.viewer.client.get(f"/pages/{kept['home']}/privacy")
    assert response.json()["origin"] is None


async def test_what_went_to_another_workspace_is_no_more_of_the_import(world, api, db):
    """Removing the import, here, takes nothing out of there."""
    wiki = FakeConfluence()
    wiki.user("anna", email="owner@example.com")
    space = wiki.space("OPEN", view=["logged_in"])
    page = wiki.page(space, "Handbook", "<p>words</p>", by="anna")
    wiki.attach(page, "map.txt", b"a map", by="anna")
    at = {space: {"name": "Open", "level_rank": 0, "open": True}}
    found = await bring_in(world.owner, world.acme, wiki.zip(), places=at)
    id = await id_of(db, found, "page", page)
    there = (await api.create_workspace(world.owner, "Beta"))["id"]
    project = (await world.owner.client.get(f"/pages/{id}")).json()["project_id"]
    moved = await world.owner.client.post(
        f"/projects/{project}/merge-into",
        json={"target_workspace_id": there, "confirm_name": "Open"},
    )
    assert moved.is_success, moved.text
    target = moved.json()["target_project_id"]
    await run_jobs()

    changed = await world.owner.client.get(f"/atlassian-imports/{found['id']}/changed-here")
    assert changed.is_success, changed.text
    await act(world.owner, found, "remove")
    await run_jobs()
    assert (await read(world.owner, found))["state"] == "removed"
    left = await world.owner.client.get(f"/pages/{id}")
    assert (left.status_code, left.json()["title"]) == (200, "Handbook")
    # Nor does another import put it back here, or write in it there.
    again = await bring_in(world.owner, world.acme, wiki.zip(), places=at)
    assert again["state"] == "done"
    assert (await world.owner.client.get(f"/pages/{id}")).json()["project_id"] == target
