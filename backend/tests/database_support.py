"""Helpers shared by the database tests: build databases, rows and queries over the API."""

from typing import Any

from .conftest import Actor


async def create_database(
    actor: Actor, project_id: str, title: str = "Tasks", **fields: Any
) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/databases", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def add_property(actor: Actor, database: dict, name: str, type: str, **config: Any) -> dict:
    response = await actor.client.post(
        f"/databases/{database['id']}/properties",
        json={"name": name, "type": type, "config": config},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_row(actor: Actor, database: dict, title: str = "Row", **fields: Any) -> dict:
    response = await actor.client.post(
        f"/databases/{database['id']}/rows", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def get_row(actor: Actor, row: dict) -> dict:
    response = await actor.client.get(f"/database-rows/{row['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def update_row(actor: Actor, row: dict, values: dict, **fields: Any) -> dict:
    current = await get_row(actor, row)
    response = await actor.client.patch(
        f"/database-rows/{row['id']}",
        json={"base_version": current["version"], "values": values, **fields},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def run_query(actor: Actor, database: dict, **body: Any) -> dict:
    response = await actor.client.post(f"/databases/{database['id']}/query", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def titles(actor: Actor, database: dict, **body: Any) -> list[str]:
    return [row["title"] for row in (await run_query(actor, database, **body))["rows"]]


def option_id(prop: dict, name: str) -> str:
    return next(option["id"] for option in prop["config"]["options"] if option["name"] == name)
