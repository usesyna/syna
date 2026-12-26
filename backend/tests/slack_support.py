"""An invented export of Slack, and what the tests of its import share."""

import json

from .conftest import Actor
from .documents import make_zip
from .search_support import run_jobs

T0 = 1_700_000_000
ANNA, BRUNO, CARLA, DINO = "U0ANNA", "U0BRUNO", "U0CARLA", "U0DINO"
GENERAL, RANDOM, BOARD, DM, DM_AWAY = "C0GENERAL", "C0RANDOM", "G0BOARD", "D0AB", "D0AWAY"


def ts(seconds: int, micro: int = 100) -> str:
    return f"{T0 + seconds}.{micro:06}"


def person(id: str, name: str, email: str | None) -> dict:
    return {"id": id, "name": name.lower(), "profile": {"real_name": name, "email": email}}


def said(user: str, seconds: int, text: str, **fields) -> dict:
    return {"type": "message", "user": user, "ts": ts(seconds), "text": text, **fields}


def export(files: dict[str, object] | None = None, **changes) -> bytes:
    """A small workspace: two public channels, a private one and two direct conversations.
    Anna, Bruno and Carla have the addresses of the owner, the editor and the viewer."""
    content: dict[str, object] = {
        "users.json": [
            person(ANNA, "Anna Rossi", "Owner@example.com"),
            person(BRUNO, "Bruno Blu", "editor@example.com"),
            person(CARLA, "Carla Neri", "viewer@example.com"),
            person(DINO, "Dino Away", "dino@elsewhere.example"),
        ],
        "channels.json": [
            {
                "id": GENERAL,
                "name": "general",
                "creator": BRUNO,
                "members": [ANNA, BRUNO, DINO],
                "topic": {"value": "All of us"},
                "pins": [{"id": ts(10), "type": "C", "created": T0 + 500}],
            },
            {"id": RANDOM, "name": "random", "members": [ANNA], "is_archived": True},
        ],
        "groups.json": [{"id": BOARD, "name": "board", "creator": ANNA, "members": [ANNA, BRUNO]}],
        "dms.json": [
            {"id": DM, "members": [BRUNO, CARLA]},
            {"id": DM_AWAY, "members": [DINO, "U0OTHER"]},
        ],
        "general/2023-11-14.json": [
            said(DINO, 5, "joined", subtype="channel_join"),
            said(
                ANNA,
                10,
                f"*Hello* <@{BRUNO}> and <@{DINO}>, see <#{RANDOM}|random> <!channel>",
                thread_ts=ts(10),
                reply_count=2,
                reactions=[
                    {"name": "+1", "users": [BRUNO, DINO], "count": 2},
                    {"name": "party_parrot", "users": [DINO], "count": 1},
                ],
            ),
            said(DINO, 20, "I am _here_ [[everyone]]", edited={"user": DINO, "ts": ts(25)}),
            said(BRUNO, 30, "a reply", thread_ts=ts(10)),
        ],
        "general/2023-11-15.json": [
            said(
                BRUNO,
                90_000,
                f"back to <https://acme.slack.com/archives/{GENERAL}/p{T0 + 10}000100|this>",
                thread_ts=ts(10),
                subtype="thread_broadcast",
            ),
            said(
                ANNA,
                90_010,
                "",
                files=[{"name": "budget.xlsx", "url_private_download": "https://evil.example/x"}],
            ),
        ],
        "random/2023-11-14.json": [said(ANNA, 40, "zebra random")],
        "board/2023-11-14.json": [said(ANNA, 50, "merger secretissimo")],
        f"{DM}/2023-11-14.json": [said(BRUNO, 60, "psst segretissimo")],
        f"{DM_AWAY}/2023-11-14.json": [said(DINO, 70, "nobody here")],
        **(files or {}),
        **changes,
    }
    return make_zip(
        {
            name: value if isinstance(value, str | bytes) else json.dumps(value)
            for name, value in content.items()
        }
    )


async def upload(actor: Actor, workspace_id: str, data: bytes) -> dict:
    response = await actor.client.post(
        f"/workspaces/{workspace_id}/slack-imports", files={"file": ("slack.zip", data)}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def act(actor: Actor, found: dict, verb: str, status: int = 200) -> dict:
    response = await actor.client.post(f"/slack-imports/{found['id']}/{verb}")
    assert response.status_code == status, response.text
    return response.json()


async def read(actor: Actor, found: dict) -> dict:
    response = await actor.client.get(f"/slack-imports/{found['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def choose(actor: Actor, found: dict, status: int = 200, **choices) -> dict:
    response = await actor.client.patch(f"/slack-imports/{found['id']}", json=choices)
    assert response.status_code == status, response.text
    return response.json()


async def analyzed(actor: Actor, workspace_id: str, data: bytes) -> dict:
    found = await upload(actor, workspace_id, data)
    await run_jobs()
    found = await read(actor, found)
    assert found["state"] == "analyzed", found["error"]
    return found


async def bring_in(actor: Actor, workspace_id: str, data: bytes, **channels) -> dict:
    """Upload, choose these channels besides the public ones, confirm and run."""
    found = await analyzed(actor, workspace_id, data)
    if channels:
        await choose(actor, found, channels=channels)
    await act(actor, found, "confirm")
    await run_jobs()
    return await read(actor, found)


def channel(found: dict, id: str) -> dict:
    return next(item for item in found["analysis"]["channels"] if item["id"] == id)
