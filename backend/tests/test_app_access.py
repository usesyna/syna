"""The Syna app on a device: how it is let in, what it holds and what takes it away."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from syna.auth import app_access
from syna.auth.app_access import DEVICE_LIFETIME, REUSE_TOLERANCE
from syna.auth.models import AppCode, AppDevice, SessionMethod, SocketTicket, User, UserSession
from syna.auth.principal import SESSION_COOKIE
from syna.auth.service import create_session
from syna.config import get_settings
from syna.pages.realtime import CLOSE_UNAUTHENTICATED
from syna.realtime.hub import CLOSE_TRY_AGAIN

from .conftest import PASSWORD, Actor, Api, Streams, World, app_code, app_tokens, bearer
from .migration_support import run_migration
from .test_pages_realtime import Collaborator, Server, server
from .test_two_step import enrol

__all__ = ["server"]

APP = "capacitor://localhost"


async def refresh(client: AsyncClient, tokens: dict):
    return await client.post("/auth/app/refresh", json={"refresh_token": tokens["refresh_token"]})


async def status_of(client: AsyncClient, tokens: dict) -> int:
    return (await client.get("/auth/me", headers=bearer(tokens["access_token"]))).status_code


# --- Letting it in ------------------------------------------------------------


async def test_the_app_is_let_in_from_the_browser(world: World, anonymous: AsyncClient) -> None:
    tokens = await app_tokens(world.editor.client, "Phone of Ed")
    assert tokens["expires_in"] == 15 * 60
    me = await anonymous.get("/auth/me", headers=bearer(tokens["access_token"]))
    assert me.json()["user"]["id"] == str(world.editor.id)
    rows = (await world.editor.client.get("/auth/sessions")).json()
    assert [(row["app"] or {}).get("name") for row in rows if not row["current"]] == ["Phone of Ed"]
    own = await anonymous.get("/auth/sessions", headers=bearer(tokens["access_token"]))
    assert [row["app"]["platform"] for row in own.json() if row["current"]] == ["ios"]


async def test_only_hashes_are_stored(world: World, db: AsyncSession) -> None:
    code = await app_code(world.editor.client)
    stored = await db.scalar(select(AppCode))
    assert code["code"] not in str(vars(stored))
    tokens = await app_tokens(world.editor.client)
    device = str(vars(await db.scalar(select(AppDevice))))
    family, _, secret = tokens["refresh_token"].removeprefix("syna_apr_").partition(".")
    assert not [part for part in (tokens["access_token"], family, secret) if part in device]


async def test_a_code_is_good_once_for_a_minute_and_for_who_asked(
    world: World, anonymous: AsyncClient, db: AsyncSession
) -> None:
    async def exchange(code: dict) -> int:
        response = await anonymous.post("/auth/app/token", json=code)
        assert response.status_code == 200 or response.json()["code"] == "app.sign_in_again"
        return response.status_code

    code = await app_code(world.editor.client)
    assert [await exchange(code), await exchange(code)] == [200, 401]
    # Another app that got hold of the code: it has not the verifier, and burns it.
    stolen = await app_code(world.editor.client)
    assert await exchange(stolen | {"verifier": "x" * 43}) == 401
    assert await exchange(stolen) == 401
    late = await app_code(world.editor.client)
    await db.execute(update(AppCode).values(expires_at=datetime.now(UTC)))
    await db.commit()
    assert await exchange(late) == 401
    # The browser signed out in the meantime.
    orphan = await app_code(world.editor.client)
    await world.editor.client.post("/auth/logout")
    assert await exchange(orphan) == 401


async def test_two_exchanges_of_a_code_sign_in_one_device(
    world: World, anonymous: AsyncClient, db: AsyncSession
) -> None:
    code = await app_code(world.editor.client)
    answers = await asyncio.gather(
        *(anonymous.post("/auth/app/token", json=code) for _ in range(4))
    )
    assert sorted(answer.status_code for answer in answers) == [200, 401, 401, 401]
    assert await db.scalar(select(func.count(AppDevice.id))) == 1


async def test_only_a_browser_lets_the_app_in(world: World, api: Api) -> None:
    in_app = await api.app(world.editor)
    body = {"challenge": "c" * 43, "name": "Another", "platform": "android"}
    refused = await in_app.post("/auth/app/codes", json=body)
    assert (refused.status_code, refused.json()["code"]) == (403, "app.browser_required")
    _, made = await api.token(world.editor, name="cli")
    token = api.client(headers=bearer(made["token"]))
    assert (await token.post("/auth/app/codes", json=body)).status_code == 403
    assert (
        await token.post("/auth/app/socket-tickets", json={"path": "/realtime"})
    ).status_code == 403
    assert (await api.client().post("/auth/app/codes", json=body)).status_code == 401


# --- Keeping it ---------------------------------------------------------------


async def test_both_tokens_change_at_every_refresh(world: World, anonymous: AsyncClient) -> None:
    first = await app_tokens(world.editor.client)
    second = (await refresh(anonymous, first)).json()
    assert await status_of(anonymous, first) == 401
    assert await status_of(anonymous, second) == 200
    third = (await refresh(anonymous, second)).json()
    assert await status_of(anonymous, third) == 200


async def test_an_expired_access_token_is_refreshed(
    world: World, anonymous: AsyncClient, db: AsyncSession
) -> None:
    tokens = await app_tokens(world.editor.client)
    await db.execute(update(AppDevice).values(access_expires_at=datetime.now(UTC)))
    await db.commit()
    assert await status_of(anonymous, tokens) == 401
    assert await status_of(anonymous, (await refresh(anonymous, tokens)).json()) == 200


async def age_first_use(db: AsyncSession) -> None:
    used_at = datetime.now(UTC) - REUSE_TOLERANCE - timedelta(seconds=1)
    await db.execute(update(AppDevice).values(used_at=used_at))
    await db.commit()


@pytest.mark.parametrize("arrives_last", [0, 1])
async def test_a_repeated_refresh_gets_the_same_answer(
    world: World, anonymous: AsyncClient, db: AsyncSession, arrives_last: int
) -> None:
    """Whichever answer the device keeps, it goes on with it."""
    first = await app_tokens(world.editor.client)
    answers = [await refresh(anonymous, first), await refresh(anonymous, first)]
    assert [answer.status_code for answer in answers] == [200, 200]
    kept = answers[arrives_last].json()
    assert await status_of(anonymous, kept) == 200
    await age_first_use(db)
    following = await refresh(anonymous, kept)
    assert following.status_code == 200
    assert await status_of(anonymous, following.json()) == 200


async def test_refreshes_at_once_agree(world: World, anonymous: AsyncClient) -> None:
    first = await app_tokens(world.editor.client)
    answers = await asyncio.gather(*(refresh(anonymous, first) for _ in range(6)))
    assert {answer.status_code for answer in answers} == {200}
    pairs = {(a.json()["access_token"], a.json()["refresh_token"]) for a in answers}
    assert len(pairs) == 1
    assert (await refresh(anonymous, answers[0].json())).status_code == 200


async def test_asking_again_does_not_make_the_moment_longer(
    world: World, anonymous: AsyncClient, db: AsyncSession
) -> None:
    first = await app_tokens(world.editor.client)
    await refresh(anonymous, first)
    again = (await refresh(anonymous, first)).json()
    await age_first_use(db)
    assert (await refresh(anonymous, first)).status_code == 401
    assert await status_of(anonymous, again) == 401


async def test_an_old_token_and_the_key_do_not_give_the_present_ones(
    world: World, anonymous: AsyncClient, db: AsyncSession
) -> None:
    first = await app_tokens(world.editor.client)
    second = (await refresh(anonymous, first)).json()
    device = await db.scalar(select(AppDevice))
    secret = second["refresh_token"].partition(".")[2]
    kept = str(vars(device))
    assert not [part for part in (secret, second["access_token"]) if part in kept]
    # It takes the random value of the rotation too, and that one alone is not enough.
    made = app_access._next(first["refresh_token"], device.rotation)
    assert made.refresh_token == second["refresh_token"]
    assert app_access._next(first["refresh_token"], "another") != made
    with patch.object(get_settings(), "secret_key", SecretStr("another key")):
        assert app_access._next(first["refresh_token"], device.rotation) != made
    await refresh(anonymous, second)
    rotation = device.rotation
    await db.refresh(device)
    assert device.rotation != rotation


@pytest.mark.parametrize("age", [1, 2])
async def test_a_token_used_before_signs_the_device_out(
    world: World, anonymous: AsyncClient, db: AsyncSession, age: int
) -> None:
    stolen = tokens = await app_tokens(world.editor.client)
    for _ in range(age):
        tokens = (await refresh(anonymous, tokens)).json()
    await age_first_use(db)
    refused = await refresh(anonymous, stolen)
    assert (refused.status_code, refused.json()["code"]) == (401, "app.sign_in_again")
    assert await status_of(anonymous, tokens) == 401
    assert (await refresh(anonymous, tokens)).status_code == 401
    # The browser that let it in is not touched.
    assert (await world.editor.client.get("/auth/me")).status_code == 200


async def test_a_made_up_token_ends_nothing(world: World, anonymous: AsyncClient) -> None:
    tokens = await app_tokens(world.editor.client)
    for made_up in ("syna_apr_x.y", "x", tokens["access_token"]):
        assert (await refresh(anonymous, {"refresh_token": made_up})).status_code == 401
    assert await status_of(anonymous, tokens) == 200


async def test_the_session_lasts_from_the_last_contact(
    world: World, anonymous: AsyncClient, db: AsyncSession
) -> None:
    tokens = await app_tokens(world.editor.client)
    of_device = UserSession.id.in_(select(AppDevice.session_id))
    soon = datetime.now(UTC) + timedelta(hours=1)
    await db.execute(update(UserSession).where(of_device).values(expires_at=soon))
    await db.commit()
    tokens = (await refresh(anonymous, tokens)).json()
    end = await db.scalar(select(UserSession.expires_at).where(of_device))
    assert end > datetime.now(UTC) + timedelta(days=29)
    await db.execute(update(UserSession).where(of_device).values(expires_at=datetime.now(UTC)))
    await db.commit()
    assert await status_of(anonymous, tokens) == 401
    assert (await refresh(anonymous, tokens)).status_code == 401


async def test_a_device_signs_in_again_after_ninety_days(
    world: World, anonymous: AsyncClient, db: AsyncSession
) -> None:
    tokens = await app_tokens(world.editor.client)
    of_device = UserSession.id.in_(select(AppDevice.session_id))
    end = datetime.now(UTC) + timedelta(days=2)
    await db.execute(update(UserSession).where(of_device).values(created_at=end - DEVICE_LIFETIME))
    await db.commit()
    tokens = (await refresh(anonymous, tokens)).json()
    assert abs(await db.scalar(select(UserSession.expires_at).where(of_device)) - end) < timedelta(
        seconds=1
    )
    past = datetime.now(UTC) - timedelta(minutes=1)
    await db.execute(
        update(UserSession)
        .where(of_device)
        .values(created_at=past - DEVICE_LIFETIME, expires_at=past)
    )
    await db.commit()
    assert await status_of(anonymous, tokens) == 401
    refused = await refresh(anonymous, tokens)
    assert (refused.status_code, refused.json()["code"]) == (401, "app.sign_in_expired")


# --- What takes it away -------------------------------------------------------


async def gone(client: AsyncClient, tokens: dict) -> bool:
    return (await status_of(client, tokens), (await refresh(client, tokens)).status_code) == (
        401,
        401,
    )


async def test_a_device_is_unlinked_from_the_browser(world: World, anonymous: AsyncClient) -> None:
    tokens = await app_tokens(world.editor.client)
    rows = (await world.editor.client.get("/auth/sessions")).json()
    [device] = [row["id"] for row in rows if row["app"]]
    assert (await world.viewer.client.delete(f"/auth/sessions/{device}")).status_code == 404
    assert (await world.editor.client.delete(f"/auth/sessions/{device}")).status_code == 204
    assert await gone(anonymous, tokens)


async def test_the_ends_of_a_session_end_the_app(world: World, anonymous: AsyncClient) -> None:
    change = {"current_password": PASSWORD, "new_password": "another-long-one"}
    tokens = await app_tokens(world.editor.client)
    assert (await world.editor.client.post("/auth/me/password", json=change)).status_code == 204
    assert await gone(anonymous, tokens)
    tokens = await app_tokens(world.editor.client)
    assert (await world.editor.client.delete("/auth/sessions")).status_code == 204
    assert await gone(anonymous, tokens)
    tokens = await app_tokens(world.editor.client)
    off = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": False}
    )
    assert off.status_code == 200
    assert await gone(anonymous, tokens)


async def test_the_app_keeps_itself_and_ends_the_others(
    world: World, api: Api, anonymous: AsyncClient
) -> None:
    other = await app_tokens(world.editor.client)
    in_app = await api.app(world.editor)
    change = {"current_password": PASSWORD, "new_password": "another-long-one"}
    assert (await in_app.post("/auth/me/password", json=change)).status_code == 204
    assert (await in_app.get("/auth/me")).status_code == 200
    assert await gone(anonymous, other)
    assert (await world.editor.client.get("/auth/me")).status_code == 401
    assert (await in_app.post("/auth/logout")).status_code == 204
    assert (await in_app.get("/auth/me")).status_code == 401


async def test_the_app_signs_itself_out(world: World, anonymous: AsyncClient) -> None:
    tokens = await app_tokens(world.editor.client)
    body = {"refresh_token": tokens["refresh_token"]}
    assert (await anonymous.post("/auth/app/sign-out", json=body)).status_code == 204
    assert await gone(anonymous, tokens)
    assert (await anonymous.post("/auth/app/sign-out", json=body)).status_code == 204


async def test_the_app_signs_itself_out_while_it_is_refused(
    world: World, anonymous: AsyncClient
) -> None:
    tokens = await app_tokens(world.editor.client)
    body = {"refresh_token": tokens["refresh_token"]}
    for on in (False, True):
        await world.owner.client.patch("/instance/settings", json={"app_enabled": on})
        assert (await anonymous.post("/auth/app/sign-out", json=body)).status_code == 204
        rows = (await world.editor.client.get("/auth/sessions")).json()
        assert [row for row in rows if row["app"]] == []
    assert await gone(anonymous, tokens)


@pytest.mark.parametrize("token", ["syna_app_expired", "syna_pat_unknown"])
async def test_a_browser_signs_out_whatever_token_comes_along(
    world: World, api: Api, token: str
) -> None:
    out = await world.editor.client.post("/auth/logout", headers=bearer(token))
    assert out.status_code == 204
    assert (await world.editor.client.get("/auth/me")).status_code == 401
    # The cookie says which one: the device whose token comes along stays.
    phone = await app_tokens(world.viewer.client)
    both = await world.viewer.client.post("/auth/logout", headers=bearer(phone["access_token"]))
    assert both.status_code == 204
    assert await status_of(api.client(), phone) == 200
    assert (await world.viewer.client.get("/auth/me")).status_code == 401


CHALLENGE = app_access._challenge_of("v" * 43)


@pytest.mark.parametrize(("for_app", "stays"), [(CHALLENGE, False), ("x" * 43, True), (None, True)])
async def test_a_browser_signed_in_to_only_for_the_app_is_signed_out(
    world: World, api: Api, anonymous: AsyncClient, for_app: str | None, stays: bool
) -> None:
    """Only the session that this very question opened: not one from another tab."""
    before = await app_tokens(world.editor.client)
    browser = api.client()
    signed_in = await browser.post(
        "/auth/login",
        params={"for_app": for_app} if for_app else None,
        json={"email": world.editor.email, "password": PASSWORD},
    )
    assert signed_in.status_code == 200
    code = await app_code(browser)
    assert (await browser.get("/auth/me")).status_code == 200
    exchanged = await anonymous.post("/auth/app/token", json=code)
    assert exchanged.status_code == 200
    assert await status_of(anonymous, exchanged.json()) == 200
    assert (await browser.get("/auth/me")).status_code == (200 if stays else 401)
    assert (await world.editor.client.get("/auth/me")).status_code == 200
    assert await status_of(anonymous, before) == 200


def test_a_sign_in_says_for_which_app_it_is() -> None:
    asked = f"/app/authorize?challenge={CHALLENGE}&state=s"
    assert app_access.asked_by(asked) == CHALLENGE
    for other in (None, "/", f"/w/acme?challenge={CHALLENGE}", "/app/authorize?challenge=short"):
        assert app_access.asked_by(other) is None


@pytest.mark.parametrize(("first", "status"), [("app", 200), ("sign-out", 401)])
async def test_signing_out_while_the_code_is_used_blocks_nobody(
    world: World,
    api: Api,
    anonymous: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
    status: int,
) -> None:
    """Whoever takes the session first, the other waits: neither holds what the first needs."""
    browser = api.client()
    login = {"email": world.editor.email, "password": PASSWORD}
    await browser.post("/auth/login", params={"for_app": CHALLENGE}, json=login)
    code = await app_code(browser)
    check, leaving = app_access.principal_of_session, []

    async def sign_out() -> None:
        leaving.append(asyncio.create_task(browser.post("/auth/logout")))
        await asyncio.sleep(0.5)

    async def sign_out_meanwhile(*args: object, **options: object):
        if first == "sign-out":
            await sign_out()
        found = await check(*args, **options)
        if first == "app":
            await sign_out()
        return found

    monkeypatch.setattr(app_access, "principal_of_session", sign_out_meanwhile)
    exchanged = await anonymous.post("/auth/app/token", json=code)
    assert exchanged.status_code == status
    assert (await leaving[0]).status_code == 204


async def test_the_instance_can_refuse_the_app(world: World, anonymous: AsyncClient) -> None:
    tokens = await app_tokens(world.editor.client)
    assert (await anonymous.get("/instance")).json()["app_contract"] == 1

    async def allow(on: bool) -> None:
        response = await world.owner.client.patch("/instance/settings", json={"app_enabled": on})
        assert response.status_code == 200

    code = await app_code(world.editor.client)
    await allow(False)
    assert (await anonymous.get("/instance")).json()["app_contract"] is None
    assert await status_of(anonymous, tokens) == 401
    for answer in (
        await refresh(anonymous, tokens),
        await anonymous.post("/auth/app/token", json=code),
        await world.editor.client.post(
            "/auth/app/codes", json={"challenge": "c" * 43, "name": "P", "platform": "ios"}
        ),
    ):
        assert (answer.status_code, answer.json()["code"]) == (403, "app.disabled")
    assert (await world.editor.client.get("/auth/me")).status_code == 200
    await allow(True)
    assert await status_of(anonymous, tokens) == 200
    assert (await refresh(anonymous, tokens)).status_code == 200


# --- What it satisfies --------------------------------------------------------


async def test_two_steps_are_asked_as_in_the_browser(
    world: World, api: Api, db: AsyncSession
) -> None:
    await enrol(world.owner)
    editor_app = await api.app(world.editor)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text
    for client in (world.editor.client, editor_app):
        refused = await client.get(f"/workspaces/{world.acme}/projects")
        assert (refused.status_code, refused.json()["code"]) == (
            403,
            "workspace.two_step_required",
        )
    # Single sign-on stays single sign-on in the app.
    browser = api.client()
    browser.cookies.set(
        SESSION_COOKIE, await create_session(db, world.editor.id, method=SessionMethod.OIDC)
    )
    await db.commit()
    in_app = await api.app(Actor(browser, world.editor.id, world.editor.email))
    assert (await in_app.get(f"/workspaces/{world.acme}/projects")).status_code == 200


async def test_letting_the_app_in_is_not_a_recent_sign_in(
    world: World, api: Api, db: AsyncSession
) -> None:
    await enrol(world.editor)
    in_app = await api.app(world.editor)
    old = datetime.now(UTC) - timedelta(hours=2)
    await db.execute(update(UserSession).values(created_at=old, two_step_at=old))
    await db.commit()
    # Nor does an old one let it in.
    body = {"challenge": "c" * 43, "name": "Another", "platform": "ios"}
    refused = await world.editor.client.post("/auth/app/codes", json=body)
    assert (refused.status_code, refused.json()["code"]) == (
        403,
        "auth.two_step_confirmation_required",
    )
    token = {"name": "cli", "read_only": True}
    change = {"current_password": PASSWORD, "new_password": "another-long-one"}
    for client in (world.editor.client, in_app):
        assert (await client.post("/auth/tokens", json=token)).status_code == 403
        assert (await client.post("/auth/me/password", json=change)).status_code == 403
    await db.execute(update(User).values(password_hash=None, two_step_enabled_at=None))
    await db.commit()
    for client in (world.editor.client, in_app):
        refused = await client.post("/auth/me/password", json={"new_password": "a-first-password"})
        assert refused.json()["code"] == "auth.recent_sign_in_required"


async def test_the_device_keeps_when_its_browser_was_signed_in_to(
    world: World, db: AsyncSession
) -> None:
    then = datetime.now(UTC) - timedelta(hours=2)
    await db.execute(update(UserSession).values(created_at=then, two_step_at=then))
    await db.commit()
    await app_tokens(world.editor.client)
    opened = await db.scalar(
        select(UserSession).join(AppDevice, AppDevice.session_id == UserSession.id)
    )
    assert (opened.created_at, opened.two_step_at) == (then, then)
    # A browser signed in to for longer than a device may be.
    old = datetime.now(UTC) - DEVICE_LIFETIME
    await db.execute(update(UserSession).values(created_at=old))
    await db.commit()
    body = {"challenge": "c" * 43, "name": "Another", "platform": "ios"}
    refused = await world.editor.client.post("/auth/app/codes", json=body)
    assert refused.json()["code"] == "auth.recent_sign_in_required"


# --- Where it comes from ------------------------------------------------------


async def test_the_origins_of_the_app_get_no_credentials(
    world: World, anonymous: AsyncClient
) -> None:
    asks = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization",
    }
    for origin in (APP, "https://localhost"):
        before = await anonymous.options("/auth/me", headers={"Origin": origin} | asks)
        assert before.status_code == 200
        answer = await anonymous.get("/instance", headers={"Origin": origin})
        for response in (before, answer):
            assert response.headers["access-control-allow-origin"] in ("*", origin)
            assert "access-control-allow-credentials" not in response.headers
        # Were a cookie to come with it, it would not write.
        written = await world.editor.client.patch(
            "/auth/me", json={"name": "Changed"}, headers={"Origin": origin}
        )
        assert written.json()["code"] == "auth.cross_site_request"
    other = await anonymous.get("/instance", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers


# --- WebSockets ---------------------------------------------------------------


async def ticket(client: AsyncClient, path: str = "/realtime") -> list[str]:
    response = await client.post("/auth/app/socket-tickets", json={"path": path})
    assert response.status_code == 201, response.text
    return ["syna", f"syna.ticket.{response.json()['ticket']}"]


async def closes(url: str, protocols: list[str], **options) -> int:
    async with connect(url, subprotocols=protocols, origin=APP, **options) as socket:
        await asyncio.wait_for(socket.wait_closed(), 10)
        return socket.close_code


async def test_a_ticket_opens_one_stream(world: World, api: Api, streams: Streams) -> None:
    in_app = await api.app(world.editor)
    protocols = await ticket(in_app)
    async with connect(streams.url, subprotocols=protocols, origin=APP) as socket:
        assert socket.subprotocol == "syna"
        assert str(world.editor.id) in await asyncio.wait_for(socket.recv(), 10)
    assert await closes(streams.url, protocols) == CLOSE_TRY_AGAIN
    # For another socket, and none at all.
    elsewhere = await ticket(in_app, f"/realtime/pages/{world.general}")
    assert await closes(streams.url, elsewhere) == CLOSE_TRY_AGAIN
    with pytest.raises(InvalidStatus):
        await connect(streams.url, origin=APP)
    with pytest.raises(InvalidStatus):
        await connect(streams.url, subprotocols=await ticket(in_app), origin="https://evil.example")


@pytest.mark.parametrize("kind", ["stream", "pages", "whiteboards"])
async def test_a_ticket_lasts_a_moment(
    world: World, api: Api, streams: Streams, server: Server, db: AsyncSession, kind: str
) -> None:
    """The device is told to ask for another one, not that it is signed out."""
    path, url = "/realtime", streams.url
    if kind != "stream":
        created = await world.editor.client.post(
            f"/projects/{world.general}/{kind}", json={"title": "Plan"}
        )
        path = f"/realtime/{kind}/{created.json()['id']}"
        url = server.url.removesuffix("/realtime/pages") + path
    in_app = await api.app(world.editor)
    protocols = await ticket(in_app, path)
    await db.execute(update(SocketTicket).values(expires_at=datetime.now(UTC)))
    await db.commit()
    assert await closes(url, protocols) == CLOSE_TRY_AGAIN
    async with connect(url, subprotocols=await ticket(in_app, path), origin=APP) as socket:
        await asyncio.wait_for(socket.recv(), 10)


async def test_the_stream_ends_with_the_device(world: World, api: Api, streams: Streams) -> None:
    in_app = await api.app(world.editor)
    stream = await streams.connect(Actor(in_app, world.editor.id, world.editor.email))
    rows = (await world.editor.client.get("/auth/sessions")).json()
    [device] = [row["id"] for row in rows if row["app"]]
    await world.editor.client.delete(f"/auth/sessions/{device}")
    assert await stream.closed() == CLOSE_UNAUTHENTICATED


async def test_a_page_is_written_from_the_app(world: World, api: Api, server: Server) -> None:
    created = await world.editor.client.post(
        f"/projects/{world.general}/pages", json={"title": "Plan"}
    )
    page = created.json()["id"]
    in_app = await api.app(world.editor)
    options = {"subprotocols": await ticket(in_app, f"/realtime/pages/{page}"), "origin": APP}
    client = await Collaborator.join(server, None, page, **options)
    await asyncio.wait_for(client.synced.wait(), 10)
    assert (await in_app.post("/auth/logout")).status_code == 204
    await asyncio.wait_for(client.socket.wait_closed(), 10)
    assert client.socket.close_code == CLOSE_UNAUTHENTICATED


# --- The migration ------------------------------------------------------------


async def test_going_back_leaves_no_session_of_the_app(world: World, db: AsyncSession) -> None:
    await app_tokens(world.editor.client)
    before = await db.scalar(select(func.count(UserSession.id)))
    await db.commit()
    try:
        await run_migration("c3f8a1d5e927", downgrade=True)
        assert await db.scalar(select(func.count(UserSession.id))) == before - 1
        await db.commit()
    finally:
        await run_migration("c3f8a1d5e927")


async def test_only_an_instance_admin_decides_whether_the_app_keeps_things_offline(
    world: World, anonymous: AsyncClient
) -> None:
    async def told() -> bool:
        return (await anonymous.get("/instance")).json()["app_offline"]

    off = {"app_offline_enabled": False}
    assert await told()
    for actor in (world.admin, world.editor):
        assert (await actor.client.patch("/instance/settings", json=off)).status_code == 403
    assert (await anonymous.patch("/instance/settings", json=off)).status_code == 401
    assert await told()
    assert (await world.owner.client.patch("/instance/settings", json=off)).status_code == 200
    assert not await told()
    # Not while the app itself is off.
    for body in ({"app_offline_enabled": True, "app_enabled": False}, {"app_enabled": True}):
        await world.owner.client.patch("/instance/settings", json=body)
        assert await told() is body["app_enabled"]
