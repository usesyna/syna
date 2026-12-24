"""The page a project opens on, and projects put away."""

from .conftest import World
from .test_pages import create


async def test_a_project_opens_on_the_page_its_admins_choose(world: World) -> None:
    home = f"/projects/{world.general}/home"
    page = await create(world.admin, world.general, "Start here", level_rank=20)
    assert (await world.admin.client.get(home)).json() == {"page_id": None}
    refused = await world.editor.client.put(home, json={"page_id": page["id"]})
    assert refused.status_code == 403
    chosen = await world.admin.client.put(home, json={"page_id": page["id"]})
    assert chosen.status_code == 200, chosen.text
    assert (await world.admin.client.get(home)).json() == {"page_id": page["id"]}
    # Whoever cannot read the page is not told that there is one.
    assert (await world.viewer.client.get(home)).json() == {"page_id": None}

    assert (await world.admin.client.delete(f"/pages/{page['id']}")).status_code == 204
    assert (await world.admin.client.get(home)).json() == {"page_id": None}
    await world.admin.client.post(f"/pages/{page['id']}/restore")
    assert (await world.admin.client.get(home)).json() == {"page_id": page["id"]}
    cleared = await world.admin.client.put(home, json={"page_id": None})
    assert cleared.json() == {"page_id": None}


async def test_the_home_is_a_page_of_the_project(world: World) -> None:
    elsewhere = await create(world.owner, world.secret, "Elsewhere")
    answer = await world.owner.client.put(
        f"/projects/{world.general}/home", json={"page_id": elsewhere["id"]}
    )
    assert answer.status_code == 404


async def test_a_project_is_put_away_and_taken_back(world: World) -> None:
    url = f"/projects/{world.secret}"
    assert (await world.owner.client.get(url)).json()["archived"] is False
    done = await world.owner.client.patch(url, json={"archived": True})
    assert done.status_code == 200, done.text
    assert done.json()["archived"] is True
    listed = (await world.owner.client.get(f"/workspaces/{world.acme}/projects")).json()
    assert {p["id"]: p["archived"] for p in listed}[world.secret] is True
    shown = (await world.owner.client.get("/me/projects")).json()
    assert world.secret not in [p["id"] for p in shown]
    apart = (await world.owner.client.get("/me/projects", params={"archived": True})).json()
    assert [p["id"] for p in apart] == [world.secret]
    assert (await world.owner.client.patch(url, json={"archived": False})).json()[
        "archived"
    ] is False

    default = await world.owner.client.patch(f"/projects/{world.general}", json={"archived": True})
    assert default.status_code == 409
    assert default.json()["code"] == "project.default_not_archived"
