"""Setup, login, sessions, invites and personal access tokens."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth import service as auth_service
from syna.auth import throttle
from syna.auth.models import PersonalAccessToken, User, UserSession
from syna.auth.principal import Principal
from syna.auth.providers import Identity, provision_user
from syna.auth.token_usage import flush_token_usage
from syna.config import Settings
from syna.instance import users as instance_users
from syna.permissions import UNLIMITED_CLEARANCE, Role
from syna.security import hash_token
from syna.workspaces import invites
from syna.workspaces import service as workspaces_service
from syna.workspaces.models import Invite, Project

from .conftest import PASSWORD, SETUP_TOKEN, Api, World, wait_until_blocked

SETUP = {
    "setup_token": SETUP_TOKEN,
    "email": "owner@example.com",
    "name": "Olivia Owner",
    "password": PASSWORD,
}

# --- Setup ------------------------------------------------------------------


async def test_status_reports_setup_until_the_first_account_exists(
    api: Api, anonymous: AsyncClient
) -> None:
    assert (await anonymous.get("/auth/status")).json() == {
        "setup_required": True,
        "identity_providers": [],
    }

    await api.setup()

    assert (await anonymous.get("/auth/status")).json() == {
        "setup_required": False,
        "identity_providers": [],
    }


async def test_setup_creates_the_instance_admin_and_logs_in(anonymous: AsyncClient) -> None:
    response = await anonymous.post("/auth/setup", json=SETUP)

    assert response.status_code == 201
    body = response.json()
    assert body["user"]["email"] == "owner@example.com"
    assert body["user"]["is_instance_admin"] is True
    assert "password_hash" not in str(body)
    assert "argon2" not in str(body)
    # The personal workspace, owned by the new user.
    [personal] = body["workspaces"]
    assert (personal["kind"], personal["role"]) == ("personal", "owner")
    assert personal["clearance_rank"] == UNLIMITED_CLEARANCE

    me = await anonymous.get("/auth/me")
    assert me.status_code == 200
    assert me.json() == body


async def test_session_cookie_attributes(anonymous: AsyncClient) -> None:
    response = await anonymous.post("/auth/setup", json=SETUP)

    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith("syna_session=")
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "secure" not in cookie
    assert "max-age=2592000" in cookie


def test_session_cookie_is_secure_when_the_base_url_is_https() -> None:
    https = Settings(
        _env_file=None, public_base_url="https://syna.example.com", secret_key="k" * 32
    )
    http = Settings(_env_file=None, public_base_url="http://localhost:5180")

    assert https.secure_cookies is True
    assert http.secure_cookies is False


async def test_json_endpoints_refuse_what_a_form_can_send(api: Api) -> None:
    owner = await api.setup()
    for content_type in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
        response = await owner.client.post(
            "/workspaces",
            content=b'{"name": "Forged"}',
            headers={"Content-Type": content_type},
        )
        assert response.status_code == 422, content_type
    assert [w["name"] for w in (await owner.client.get("/workspaces")).json()] == ["Olivia Owner"]


async def test_cookie_requests_from_another_site_are_refused(api: Api, world: World) -> None:
    owner = world.owner.client
    evil = {"Origin": "https://evil.example.com"}
    refused = {
        "detail": "This request comes from another site",
        "code": "auth.cross_site_request",
        "params": {},
    }

    # A JSON write, a write without a body and an upload, sent with the session cookie.
    for request in (
        owner.post("/workspaces", json={"name": "Forged"}, headers=evil),
        owner.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}", headers=evil),
        owner.post(
            f"/projects/{world.general}/attachments",
            files={"file": ("a.png", b"\x89PNG data", "image/png")},
            data={"level_rank": "0"},
            headers=evil,
        ),
        owner.post("/workspaces", json={"name": "Forged"}, headers={"Origin": "null"}),
        owner.post("/workspaces", json={"name": "Forged"}, headers={"Sec-Fetch-Site": "same-site"}),
        owner.post(
            "/workspaces", json={"name": "Forged"}, headers={"Sec-Fetch-Site": "cross-site"}
        ),
    ):
        response = await request
        assert (response.status_code, response.json()) == (403, refused)
    names = [w["name"] for w in (await owner.get("/workspaces")).json()]
    assert "Forged" not in names
    assert (await owner.get(f"/workspaces/{world.acme}/members")).status_code == 200

    # Reading is not affected; the web application, the API's own host and clients that
    # send neither header (not a browser) are.
    assert (await owner.get("/auth/me", headers=evil)).status_code == 200
    for headers in (
        {"Origin": "http://localhost:5180"},
        {"Origin": "http://test"},
        {"Sec-Fetch-Site": "same-origin"},
        {},
    ):
        created = await owner.post("/workspaces", json={"name": "Allowed"}, headers=headers)
        assert created.status_code == 201, headers

    # A token is not sent by browsers on their own; public pages and webhooks have no session.
    token_client, _ = await api.token(world.owner)
    created = await token_client.post("/workspaces", json={"name": "By token"}, headers=evil)
    assert created.status_code == 201
    hook = await owner.post("/hooks/unknown", content=b"{}", headers=evil)
    assert (hook.status_code, hook.json()["code"]) != (403, "auth.cross_site_request")


async def test_setup_works_only_once(api: Api, anonymous: AsyncClient) -> None:
    await api.setup()

    response = await anonymous.post("/auth/setup", json={**SETUP, "email": "second@example.com"})

    assert response.status_code == 409
    assert "syna_session" not in anonymous.cookies


async def test_setup_validates_email_and_password(anonymous: AsyncClient) -> None:
    assert (
        await anonymous.post("/auth/setup", json={**SETUP, "password": "short"})
    ).status_code == 422
    assert (await anonymous.post("/auth/setup", json={**SETUP, "email": "nope"})).status_code == 422
    assert (await anonymous.get("/auth/status")).json()["setup_required"] is True


# --- Login and sessions -----------------------------------------------------


async def test_login_and_logout(api: Api, anonymous: AsyncClient) -> None:
    await api.setup()

    login = await anonymous.post(
        "/auth/login", json={"email": "Owner@Example.com", "password": PASSWORD}
    )
    assert login.status_code == 200
    assert login.json()["user"]["email"] == "owner@example.com"
    assert (await anonymous.get("/auth/me")).status_code == 200

    assert (await anonymous.post("/auth/logout")).status_code == 204
    assert "syna_session" not in anonymous.cookies
    assert (await anonymous.get("/auth/me")).status_code == 401


async def test_logout_invalidates_the_session_on_the_server(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    token = owner.client.cookies["syna_session"]

    await owner.client.post("/auth/logout")

    assert await db.scalar(select(UserSession.id)) is None
    replayed = api.client(cookies={"syna_session": token})
    assert (await replayed.get("/auth/me")).status_code == 401


async def test_login_rejects_wrong_credentials_without_telling_which(
    api: Api, anonymous: AsyncClient
) -> None:
    await api.setup()

    wrong_password = await anonymous.post(
        "/auth/login", json={"email": "owner@example.com", "password": "not-the-password"}
    )
    unknown_email = await anonymous.post(
        "/auth/login", json={"email": "nobody@example.com", "password": PASSWORD}
    )

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()
    assert "syna_session" not in anonymous.cookies


async def test_session_token_and_password_are_stored_hashed(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    token = owner.client.cookies["syna_session"]

    stored = await db.scalar(select(UserSession.token_hash))
    password_hash = await db.scalar(select(User.password_hash))

    assert stored == hash_token(token)
    assert stored != token
    assert password_hash is not None
    assert password_hash.startswith("$argon2id$")


async def test_expired_session_is_rejected(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    await db.execute(
        update(UserSession).values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()

    assert (await owner.client.get("/auth/me")).status_code == 401


async def test_me_requires_authentication(api: Api, anonymous: AsyncClient) -> None:
    assert (await anonymous.get("/auth/me")).status_code == 401
    forged = api.client(cookies={"syna_session": "forged"})
    assert (await forged.get("/auth/me")).status_code == 401


# --- Invites ----------------------------------------------------------------


async def test_invited_person_creates_an_account_and_joins(
    api: Api, anonymous: AsyncClient
) -> None:
    owner = await api.setup()
    acme = await api.create_workspace(owner, "Acme")
    token = await api.invite(
        owner, acme["id"], "New.Person@Example.com", role="editor", clearance_rank=20
    )

    info = await anonymous.get(f"/auth/invites/{token}")
    assert info.status_code == 200
    assert info.json() == {
        "workspace_id": acme["id"],
        "workspace_slug": "acme",
        "workspace_name": "Acme",
        "email": "new.person@example.com",
        "role": "editor",
        "projects": [],
        "open_projects": 1,
        "all_projects": True,
        "is_external": False,
        "invited_by_name": "Olivia Owner",
        "expires_at": info.json()["expires_at"],
        "account_exists": False,
    }

    accepted = await anonymous.post(
        f"/auth/invites/{token}/accept", json={"name": "Nia New", "password": PASSWORD}
    )
    assert accepted.status_code == 200
    body = accepted.json()
    assert body["user"] == {
        "id": body["user"]["id"],
        "email": "new.person@example.com",
        "name": "Nia New",
        "avatar_url": None,
        "is_instance_admin": False,
        "language": None,
        "text_size": 100,
        "time_zone": None,
        "two_step_enabled": False,
        "has_password": True,
    }
    by_kind = {workspace["kind"]: workspace for workspace in body["workspaces"]}
    assert by_kind["personal"]["role"] == "owner"
    assert (by_kind["company"]["id"], by_kind["company"]["role"]) == (acme["id"], "editor")
    assert by_kind["company"]["clearance_rank"] == 20
    # Accepting logs the new user in.
    assert (await anonymous.get("/auth/me")).json() == body


async def test_invite_can_be_used_only_once(api: Api, anonymous: AsyncClient) -> None:
    owner = await api.setup()
    acme = await api.create_workspace(owner, "Acme")
    token = await api.invite(owner, acme["id"], "new@example.com")
    account = {"name": "New", "password": PASSWORD}
    assert (await anonymous.post(f"/auth/invites/{token}/accept", json=account)).status_code == 200

    other = api.client()
    assert (await other.get(f"/auth/invites/{token}")).status_code == 404
    assert (await other.post(f"/auth/invites/{token}/accept", json=account)).status_code == 404


async def test_new_account_needs_name_and_password(api: Api, anonymous: AsyncClient) -> None:
    owner = await api.setup()
    acme = await api.create_workspace(owner, "Acme")
    token = await api.invite(owner, acme["id"], "new@example.com")

    assert (await anonymous.post(f"/auth/invites/{token}/accept", json={})).status_code == 422
    weak = await anonymous.post(
        f"/auth/invites/{token}/accept", json={"name": "New", "password": "short"}
    )
    assert weak.status_code == 422
    # The invite is still usable.
    assert (await anonymous.get(f"/auth/invites/{token}")).status_code == 200


async def test_logged_in_user_just_joins(api: Api, world: World) -> None:
    token = await api.invite(
        world.owner, world.acme, world.outsider.email, role="viewer", clearance_rank=0
    )

    accepted = await world.outsider.client.post(f"/auth/invites/{token}/accept", json={})

    assert accepted.status_code == 200
    acme = next(w for w in accepted.json()["workspaces"] if w["id"] == world.acme)
    assert (acme["role"], acme["clearance_rank"]) == ("viewer", 0)
    assert accepted.json()["user"]["id"] == str(world.outsider.id)


async def test_existing_account_must_log_in_to_accept(
    api: Api, anonymous: AsyncClient, world: World
) -> None:
    token = await api.invite(world.owner, world.acme, world.outsider.email)

    info = await anonymous.get(f"/auth/invites/{token}")
    assert info.json()["account_exists"] is True
    hijack = await anonymous.post(
        f"/auth/invites/{token}/accept", json={"name": "Mallory", "password": PASSWORD}
    )
    assert hijack.status_code == 409
    assert (await anonymous.get("/auth/me")).status_code == 401


async def test_member_cannot_be_invited_twice(world: World) -> None:
    again = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": world.editor.email, "role": "viewer", "clearance_rank": 0},
    )

    assert again.status_code == 409


async def test_logged_in_user_accepts_only_an_invite_for_their_own_email(
    api: Api, world: World
) -> None:
    token = await api.invite(world.owner, world.acme, "someone@example.com")

    accepted = await world.outsider.client.post(f"/auth/invites/{token}/accept", json={})

    assert accepted.status_code == 403
    assert (await world.outsider.client.get(f"/workspaces/{world.acme}")).status_code == 404
    # Refusing does not consume the invite.
    assert (await world.outsider.client.get(f"/auth/invites/{token}")).status_code == 200


async def test_expired_or_unknown_invite_is_not_found(
    api: Api, anonymous: AsyncClient, db: AsyncSession
) -> None:
    owner = await api.setup()
    acme = await api.create_workspace(owner, "Acme")
    token = await api.invite(owner, acme["id"], "new@example.com")
    await db.execute(update(Invite).values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    await db.commit()
    account = {"name": "New", "password": PASSWORD}

    for invite_token in (token, "unknown"):
        assert (await anonymous.get(f"/auth/invites/{invite_token}")).status_code == 404
        accepted = await anonymous.post(f"/auth/invites/{invite_token}/accept", json=account)
        assert accepted.status_code == 404
    assert (await anonymous.get("/auth/me")).status_code == 401


async def test_invite_token_is_stored_hashed(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    acme = await api.create_workspace(owner, "Acme")
    token = await api.invite(owner, acme["id"], "new@example.com")

    assert await db.scalar(select(Invite.token_hash)) == hash_token(token)


async def test_pending_invite_gets_a_new_link(
    api: Api, anonymous: AsyncClient, db: AsyncSession, world: World
) -> None:
    old = await api.invite(world.owner, world.acme, "new@example.com", clearance_rank=20)
    [pending] = (await world.admin.client.get(f"/workspaces/{world.acme}/invites")).json()
    url = f"/workspaces/{world.acme}/invites/{pending['id']}/regenerate"

    regenerated = await world.admin.client.post(url)

    assert regenerated.status_code == 200
    body = regenerated.json()
    assert body["token"] != old
    assert body["link"] == f"http://localhost:5180/invite/{body['token']}"
    assert (body["id"], body["email"], body["role"]) == (pending["id"], "new@example.com", "editor")
    stored = await db.scalar(select(Invite.token_hash).where(Invite.id == uuid.UUID(pending["id"])))
    assert stored == hash_token(body["token"])
    assert (await anonymous.get(f"/auth/invites/{old}")).status_code == 404
    assert (await anonymous.get(f"/auth/invites/{body['token']}")).status_code == 200
    [event] = await api.audit(world.owner, world.acme, action="invite.regenerate")
    assert (event["target_id"], event["metadata"]) == (pending["id"], {"email": "new@example.com"})
    several = ["invite.regenerate", "invite.create"]
    both = await api.audit(world.owner, world.acme, action=several)
    assert {entry["action"] for entry in both} == set(several)

    accepted = await anonymous.post(
        f"/auth/invites/{body['token']}/accept", json={"name": "New", "password": PASSWORD}
    )
    assert accepted.status_code == 200
    gone = await world.admin.client.post(url)
    assert (gone.status_code, gone.json()["code"]) == (404, "invite.not_found")


async def test_invite_link_is_regenerated_with_the_permissions_of_creating_it(
    api: Api, world: World
) -> None:
    await api.invite(world.owner, world.acme, "high@example.com", clearance_rank=30)
    await api.invite(world.owner, world.acme, "low@example.com", clearance_rank=10)
    pending = {
        invite["email"]: invite["id"]
        for invite in (await world.owner.client.get(f"/workspaces/{world.acme}/invites")).json()
    }
    url = f"/workspaces/{world.acme}/invites/{{}}/regenerate"

    above = await world.admin.client.post(url.format(pending["high@example.com"]))
    assert (above.status_code, above.json()["code"]) == (403, "permission.clearance_above_own")
    as_editor = await world.editor.client.post(url.format(pending["low@example.com"]))
    assert (as_editor.status_code, as_editor.json()["code"]) == (403, "permission.duty_required")
    foreign = await world.outsider.client.post(url.format(pending["low@example.com"]))
    assert foreign.status_code == 404
    elsewhere = await world.owner.client.post(
        f"/workspaces/{world.other}/invites/{pending['low@example.com']}/regenerate"
    )
    assert (elsewhere.status_code, elsewhere.json()["code"]) == (404, "invite.not_found")
    assert (
        await world.admin.client.post(url.format(pending["low@example.com"]))
    ).status_code == 200


async def test_only_owners_and_admins_invite(anonymous: AsyncClient, world: World) -> None:
    invite = {"email": "new@example.com", "role": "viewer", "clearance_rank": 0}
    url = f"/workspaces/{world.acme}/invites"

    assert (await world.owner.client.post(url, json=invite)).status_code == 201
    assert (await world.admin.client.post(url, json=invite)).status_code == 201
    assert (await world.editor.client.post(url, json=invite)).status_code == 403
    assert (await world.viewer.client.post(url, json=invite)).status_code == 403
    assert (await world.outsider.client.post(url, json=invite)).status_code == 404
    assert (await anonymous.post(url, json=invite)).status_code == 401


async def test_admin_invites_within_their_own_limits(world: World) -> None:
    url = f"/workspaces/{world.acme}/invites"
    invite = {"email": "new@example.com", "role": "editor", "clearance_rank": 20}

    assert (await world.admin.client.post(url, json=invite)).status_code == 201
    as_admin = await world.admin.client.post(url, json={**invite, "role": "admin"})
    assert (as_admin.status_code, as_admin.json()["code"]) == (403, "permission.owner_only")
    above = await world.admin.client.post(url, json={**invite, "clearance_rank": 30})
    assert above.status_code == 403
    as_owner = await world.admin.client.post(url, json={**invite, "role": "owner"})
    assert as_owner.status_code == 403

    assert (
        await world.owner.client.post(url, json={**invite, "role": "owner", "clearance_rank": 30})
    ).status_code == 201


async def test_invite_clearance_must_be_an_existing_level(world: World) -> None:
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": "new@example.com", "role": "viewer", "clearance_rank": 15},
    )

    assert response.status_code == 422


async def test_personal_workspace_cannot_have_other_members(api: Api) -> None:
    owner = await api.setup()
    [personal] = (await owner.client.get("/workspaces")).json()

    response = await owner.client.post(
        f"/workspaces/{personal['id']}/invites",
        json={"email": "friend@example.com", "role": "viewer", "clearance_rank": 0},
    )

    assert response.status_code == 409


async def test_invite_describes_the_workspace_and_projects_it_grants(
    api: Api, anonymous: AsyncClient, db: AsyncSession, world: World
) -> None:
    removed = await api.create_project(world.owner, world.acme, "Gone")
    created = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={
            "email": world.outsider.email,
            "role": "viewer",
            "clearance_rank": 0,
            "projects": [
                {"project_id": world.secret, "role": "editor"},
                {"project_id": removed["id"]},
            ],
        },
    )
    token = created.json()["token"]
    assert created.json()["link"] == f"http://localhost:5180/invite/{token}"
    await db.delete(await db.get_one(Project, uuid.UUID(removed["id"])))
    await db.commit()

    info = (await anonymous.get(f"/auth/invites/{token}")).json()

    assert (info["workspace_id"], info["workspace_slug"], info["workspace_name"]) == (
        world.acme,
        "acme",
        "Acme",
    )
    assert info["projects"] == [{"id": world.secret, "name": "Secret", "role": "editor"}]
    assert info["account_exists"] is True


async def test_invite_errors_have_codes(api: Api, anonymous: AsyncClient, world: World) -> None:
    token = await api.invite(world.owner, world.acme, "someone@example.com")
    taken = await api.invite(world.owner, world.acme, world.outsider.email)

    wrong_account = await world.outsider.client.post(f"/auth/invites/{token}/accept", json={})
    no_details = await anonymous.post(f"/auth/invites/{token}/accept", json={})
    must_log_in = await anonymous.post(
        f"/auth/invites/{taken}/accept", json={"name": "M", "password": PASSWORD}
    )
    unknown = await anonymous.get("/auth/invites/unknown")

    assert wrong_account.json()["code"] == "invite.email_mismatch"
    assert no_details.json()["code"] == "invite.account_details_required"
    assert must_log_in.json()["code"] == "invite.account_exists"
    assert unknown.json()["code"] == "invite.not_found"


async def test_one_person_accepting_two_invites_at_once_gets_a_conflict(
    api: Api, anonymous: AsyncClient, db: AsyncSession, world: World
) -> None:
    """Both acceptances create the account: the one that loses the race is told to log in."""
    token = await api.invite(world.owner, world.acme, "new@example.com")
    other_token = await api.invite(world.owner, world.other, "new@example.com")
    invite = await invites.get_pending_invite(db, other_token, lock=True)
    user = await provision_user(
        db,
        Identity("local", "new@example.com", "new@example.com", "New"),
        {"password": PASSWORD},
    )
    await invites.accept_invite(db, invite, user)

    racing = asyncio.create_task(
        anonymous.post(f"/auth/invites/{token}/accept", json={"name": "New", "password": PASSWORD})
    )
    await wait_until_blocked(racing)
    await db.commit()

    response = await racing
    assert (response.status_code, response.json()["code"]) == (409, "invite.account_exists")
    assert (await anonymous.get(f"/auth/invites/{token}")).status_code == 200


# --- Profile and sessions ---------------------------------------------------


async def test_profile_name_and_language_can_be_changed(api: Api) -> None:
    owner = await api.setup()
    assert (await owner.client.get("/auth/me")).json()["user"]["language"] is None

    renamed = await owner.client.patch("/auth/me", json={"name": "  Olivia O.  ", "language": "it"})
    assert renamed.status_code == 200
    user = renamed.json()["user"]
    assert (user["name"], user["language"]) == ("Olivia O.", "it")

    kept = (await owner.client.patch("/auth/me", json={})).json()["user"]
    assert (kept["name"], kept["language"]) == ("Olivia O.", "it")
    reset = (await owner.client.patch("/auth/me", json={"language": None})).json()["user"]
    assert (reset["name"], reset["language"]) == ("Olivia O.", None)
    unsupported = await owner.client.patch("/auth/me", json={"language": "fr"})
    assert unsupported.status_code == 422

    [event, *_] = await api.audit(owner, action="user.update_profile")
    assert event["metadata"]["changes"] == {"language": {"from": "it", "to": None}}


async def test_text_size_is_saved_with_the_account(api: Api) -> None:
    owner = await api.setup()
    assert (await owner.client.get("/auth/me")).json()["user"]["text_size"] == 100

    bigger = await owner.client.patch("/auth/me", json={"text_size": 125})
    assert bigger.status_code == 200
    assert bigger.json()["user"]["text_size"] == 125

    kept = (await owner.client.patch("/auth/me", json={"name": "Olivia O."})).json()["user"]
    assert kept["text_size"] == 125
    assert (await owner.client.get("/auth/me")).json()["user"]["text_size"] == 125

    for unsupported in (120, 0, "large"):
        refused = await owner.client.patch("/auth/me", json={"text_size": unsupported})
        assert refused.status_code == 422

    events = await api.audit(owner, action="user.update_profile")
    changes = [event["metadata"]["changes"] for event in events]
    assert {"text_size": {"from": 100, "to": 125}} in changes


async def test_profile_is_changed_only_from_a_browser_session(api: Api) -> None:
    owner = await api.setup()
    token_client, _ = await api.token(owner)

    for response in (
        await token_client.patch("/auth/me", json={"name": "Bot"}),
        await token_client.post(
            "/auth/me/password",
            json={"current_password": PASSWORD, "new_password": "another-password"},
        ),
        await token_client.get("/auth/sessions"),
        await token_client.delete("/auth/sessions"),
    ):
        assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")


async def test_changing_the_password_ends_the_other_sessions(api: Api) -> None:
    owner = await api.setup()
    other = api.client()
    login = {"email": owner.email, "password": PASSWORD}
    assert (await other.post("/auth/login", json=login)).status_code == 200
    token_client, _ = await api.token(owner)

    changed = await owner.client.post(
        "/auth/me/password",
        json={"current_password": PASSWORD, "new_password": "another-password"},
    )

    assert changed.status_code == 204
    assert (await owner.client.get("/auth/me")).status_code == 200
    assert (await other.get("/auth/me")).status_code == 401
    # Tokens are not sessions: they keep working.
    assert (await token_client.get("/auth/me")).status_code == 200
    relogin = api.client()
    assert (await relogin.post("/auth/login", json=login)).status_code == 401
    assert (
        await relogin.post("/auth/login", json={**login, "password": "another-password"})
    ).status_code == 200
    [event] = await api.audit(owner, action="user.change_password")
    assert (event["outcome"], event["metadata"]) == ("success", {"ended_sessions": 1})


async def test_changing_the_password_needs_the_current_one(api: Api) -> None:
    owner = await api.setup()

    for _ in range(5):
        wrong = await owner.client.post(
            "/auth/me/password",
            json={"current_password": "not-the-password", "new_password": "another-password"},
        )
        assert (wrong.status_code, wrong.json()["code"]) == (422, "auth.wrong_password")
    throttled = await owner.client.post(
        "/auth/me/password",
        json={"current_password": PASSWORD, "new_password": "another-password"},
    )

    assert (throttled.status_code, throttled.json()["code"]) == (429, "auth.throttled")
    assert throttled.json()["params"]["retry_after"] > 0
    events = await api.audit(owner, action="user.change_password")
    assert {event["outcome"] for event in events} == {"failure"}
    assert len(events) == 5
    weak = await owner.client.post(
        "/auth/me/password", json={"current_password": PASSWORD, "new_password": "short"}
    )
    assert weak.json()["code"] == "request.invalid"


async def test_account_without_a_password_sets_one_from_a_recent_session(
    api: Api, anonymous: AsyncClient, db: AsyncSession, world: World
) -> None:
    """Accounts created through single sign-on have no password until their owner sets one."""
    await db.execute(update(User).where(User.id == world.editor.id).values(password_hash=None))
    await db.commit()
    me = (await world.editor.client.get("/auth/me")).json()
    assert me["user"]["has_password"] is False

    # Password sign-in fails exactly like an unknown account.
    no_password = await anonymous.post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    unknown = await anonymous.post(
        "/auth/login", json={"email": "nobody@example.com", "password": PASSWORD}
    )
    assert no_password.status_code == unknown.status_code == 401
    assert no_password.json() == unknown.json()
    two_step = await world.editor.client.post("/auth/two-step/setup", json={"password": ""})
    assert (two_step.status_code, two_step.json()["code"]) == (409, "two_step.password_required")

    # Only from a session opened in the last minutes.
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.editor.id)
        .values(created_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    stale = await world.editor.client.post(
        "/auth/me/password", json={"new_password": "a-first-password"}
    )
    assert (stale.status_code, stale.json()["code"]) == (403, "auth.recent_sign_in_required")
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.editor.id)
        .values(created_at=datetime.now(UTC))
    )
    await db.commit()
    token_client, _ = await api.token(world.editor)
    by_token = await token_client.post("/auth/me/password", json={"new_password": "a-first-one"})
    assert by_token.status_code == 403

    created = await world.editor.client.post(
        "/auth/me/password", json={"new_password": "a-first-password"}
    )
    assert created.status_code == 204
    [event] = await api.audit(world.owner, action="user.set_password")
    assert event["actor"]["user_id"] == str(world.editor.id)
    signed_in = await anonymous.post(
        "/auth/login", json={"email": world.editor.email, "password": "a-first-password"}
    )
    assert signed_in.status_code == 200
    # From now on the current password is required.
    again = await world.editor.client.post(
        "/auth/me/password", json={"new_password": "another-password"}
    )
    assert (again.status_code, again.json()["code"]) == (422, "auth.wrong_password")


async def test_sessions_can_be_listed_and_ended(api: Api, world: World) -> None:
    owner = world.outsider
    second, third = api.client(), api.client()
    for client in (second, third):
        login = {"email": owner.email, "password": PASSWORD}
        assert (await client.post("/auth/login", json=login)).status_code == 200

    sessions = (await owner.client.get("/auth/sessions")).json()
    assert len(sessions) == 3
    assert [session["current"] for session in sessions].count(True) == 1
    [current] = [session for session in sessions if session["current"]]
    second_id = next(
        session["id"]
        for session in (await second.get("/auth/sessions")).json()
        if session["current"]
    )

    assert (await owner.client.delete(f"/auth/sessions/{second_id}")).status_code == 204
    assert (await second.get("/auth/me")).status_code == 401
    again = await owner.client.delete(f"/auth/sessions/{second_id}")
    assert (again.status_code, again.json()["code"]) == (404, "session.not_found")
    # Nobody ends the session of someone else.
    foreign = await world.editor.client.delete(f"/auth/sessions/{current['id']}")
    assert foreign.status_code == 404

    assert (await owner.client.delete("/auth/sessions")).status_code == 204
    assert (await third.get("/auth/me")).status_code == 401
    assert [s["id"] for s in (await owner.client.get("/auth/sessions")).json()] == [current["id"]]
    actions = [event["action"] for event in await api.audit(world.owner)]
    assert {"session.end", "session.end_others"} <= set(actions)


# --- Personal access tokens -------------------------------------------------


async def test_token_lifecycle(api: Api) -> None:
    owner = await api.setup()

    client, created = await api.token(owner, name="CI")
    assert created["token"].startswith("syna_pat_")
    assert (created["name"], created["workspace_id"], created["read_only"]) == ("CI", None, False)
    assert created["last_used_at"] is None

    me = await client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["id"] == str(owner.id)

    await flush_token_usage()
    [listed] = (await owner.client.get("/auth/tokens")).json()
    assert listed["id"] == created["id"]
    assert listed["last_used_at"] is not None
    assert "token" not in listed
    assert "token_hash" not in listed

    assert (await owner.client.delete(f"/auth/tokens/{created['id']}")).status_code == 204
    assert (await client.get("/auth/me")).status_code == 401
    assert (await owner.client.get("/auth/tokens")).json() == []
    assert (await owner.client.delete(f"/auth/tokens/{created['id']}")).status_code == 404


async def test_access_token_is_stored_as_sha256(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    _, created = await api.token(owner)

    stored = await db.scalar(select(PersonalAccessToken.token_hash))

    assert stored == hash_token(created["token"])
    assert len(stored) == 64


async def test_invalid_bearer_is_rejected_even_with_a_valid_session(api: Api) -> None:
    owner = await api.setup()

    for value in ("Bearer syna_pat_unknown", "Bearer not-a-token"):
        response = await owner.client.get("/auth/me", headers={"Authorization": value})
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


async def test_expired_token_is_rejected(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    past = datetime.now(UTC) - timedelta(minutes=1)
    future = datetime.now(UTC) + timedelta(days=1)

    created = await owner.client.post(
        "/auth/tokens", json={"name": "late", "expires_at": past.isoformat()}
    )
    assert created.status_code == 422

    client, _ = await api.token(owner, expires_at=future.isoformat())
    assert (await client.get("/auth/me")).status_code == 200
    await db.execute(update(PersonalAccessToken).values(expires_at=past))
    await db.commit()
    assert (await client.get("/auth/me")).status_code == 401


async def test_tokens_are_managed_only_from_a_browser_session(api: Api, world: World) -> None:
    client, created = await api.token(world.owner)
    token = await api.invite(world.owner, world.other, "new@example.com")

    assert (await client.get("/auth/tokens")).status_code == 403
    assert (await client.post("/auth/tokens", json={"name": "child"})).status_code == 403
    assert (await client.delete(f"/auth/tokens/{created['id']}")).status_code == 403
    assert (await client.post(f"/auth/invites/{token}/accept", json={})).status_code == 403


async def test_tokens_belong_to_their_owner(api: Api, world: World) -> None:
    _, created = await api.token(world.owner)

    assert (await world.admin.client.get("/auth/tokens")).json() == []
    stolen = await world.admin.client.delete(f"/auth/tokens/{created['id']}")
    assert stolen.status_code == 404
    assert len((await world.owner.client.get("/auth/tokens")).json()) == 1


async def test_credentials_of_a_deactivated_account_resolve_to_nobody(
    api: Api, db: AsyncSession, world: World
) -> None:
    """Even if a session or a token outlived the deactivation, it is not honoured."""
    token_client, _ = await api.token(world.editor)
    await db.execute(update(User).where(User.id == world.editor.id).values(is_active=False))
    await db.commit()

    assert (await world.editor.client.get("/auth/me")).status_code == 401
    assert (await token_client.get("/auth/me")).status_code == 401


async def test_token_created_while_the_account_is_deactivated_does_not_survive(
    db: AsyncSession, world: World
) -> None:
    await instance_users.update_user(db, world.editor.id, is_active=False, is_instance_admin=None)

    created = asyncio.create_task(world.editor.client.post("/auth/tokens", json={"name": "late"}))
    await wait_until_blocked(created)
    await db.commit()

    assert (await created).status_code == 401
    assert (await db.scalar(select(func.count()).select_from(PersonalAccessToken))) == 0


async def test_token_created_while_leaving_the_workspace_does_not_survive(
    db: AsyncSession, world: World
) -> None:
    owner = await permissions.require_workspace_access(
        db, world.owner.principal, uuid.UUID(world.acme)
    )
    await workspaces_service.remove_member(db, owner, world.editor.id)

    created = asyncio.create_task(
        world.editor.client.post("/auth/tokens", json={"name": "late", "workspace_id": world.acme})
    )
    await wait_until_blocked(created)
    await db.commit()

    assert (await created).status_code == 404
    assert (await db.scalar(select(func.count()).select_from(PersonalAccessToken))) == 0


async def test_sign_in_racing_a_password_reset_opens_no_session(
    api: Api, anonymous: AsyncClient, db: AsyncSession
) -> None:
    """The old password is checked, then the reset commits: no session must survive it."""
    owner = await api.setup()
    user = await auth_service.get_user_by_email(db, owner.email)
    assert user is not None
    await auth_service.set_password(db, user, "a-brand-new-password")

    login = asyncio.create_task(
        anonymous.post("/auth/login", json={"email": owner.email, "password": PASSWORD})
    )
    await wait_until_blocked(login)
    await db.commit()

    assert (await login).status_code == 401
    assert (await anonymous.get("/auth/me")).status_code == 401


async def test_sign_in_racing_a_deactivation_opens_no_session(
    api: Api, db: AsyncSession, world: World
) -> None:
    await instance_users.update_user(db, world.editor.id, is_active=False, is_instance_admin=None)
    client = api.client()

    login = asyncio.create_task(
        client.post("/auth/login", json={"email": world.editor.email, "password": PASSWORD})
    )
    await wait_until_blocked(login)
    await db.commit()

    assert (await login).status_code == 403
    reactivated = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": True}
    )
    assert reactivated.status_code == 200
    assert (await client.get("/auth/me")).status_code == 401


# --- Throttling -------------------------------------------------------------


async def test_repeated_failed_sign_ins_are_throttled_per_email(
    api: Api, anonymous: AsyncClient
) -> None:
    owner = await api.setup()
    wrong = {"email": owner.email, "password": "not-the-password"}
    right = {"email": owner.email, "password": PASSWORD}

    for _ in range(throttle.MAX_FAILURES_PER_EMAIL):
        assert (await anonymous.post("/auth/login", json=wrong)).status_code == 401

    blocked = await anonymous.post("/auth/login", json=right)
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["retry-after"]) <= throttle.WINDOW.total_seconds()
    assert "syna_session" not in anonymous.cookies
    # Other accounts are not affected, and existing sessions keep working.
    other = await anonymous.post("/auth/login", json={"email": "x@example.com", "password": "x"})
    assert other.status_code == 401
    assert (await owner.client.get("/auth/me")).status_code == 200


async def test_concurrent_sign_ins_cannot_outrun_the_throttle(
    api: Api, anonymous: AsyncClient
) -> None:
    owner = await api.setup()
    wrong = {"email": owner.email, "password": "not-the-password"}
    attempts = 3 * throttle.MAX_FAILURES_PER_EMAIL

    responses = await asyncio.gather(
        *(anonymous.post("/auth/login", json=wrong) for _ in range(attempts))
    )

    codes = [response.status_code for response in responses]
    assert codes.count(401) == throttle.MAX_FAILURES_PER_EMAIL
    assert codes.count(429) == attempts - throttle.MAX_FAILURES_PER_EMAIL


async def test_successful_sign_in_clears_the_failures_of_the_email(
    api: Api, anonymous: AsyncClient
) -> None:
    owner = await api.setup()
    wrong = {"email": owner.email, "password": "not-the-password"}
    right = {"email": owner.email, "password": PASSWORD}

    for _ in range(3):
        for _ in range(throttle.MAX_FAILURES_PER_EMAIL - 1):
            assert (await anonymous.post("/auth/login", json=wrong)).status_code == 401
        assert (await anonymous.post("/auth/login", json=right)).status_code == 200


async def test_failed_sign_ins_are_throttled_per_address(
    api: Api, anonymous: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await api.setup()
    monkeypatch.setattr(throttle, "MAX_FAILURES_PER_IP", 3)

    for n in range(3):
        guess = {"email": f"user{n}@example.com", "password": "guess"}
        assert (await anonymous.post("/auth/login", json=guess)).status_code == 401

    blocked = await anonymous.post("/auth/login", json={"email": owner.email, "password": PASSWORD})
    assert blocked.status_code == 429


def test_admitted_attempt_counts_as_a_failure_until_it_succeeds() -> None:
    limiter = throttle.LoginThrottle()

    assert limiter.attempt("a@example.com", "10.0.0.1") is None
    assert limiter.attempt("b@example.com", "10.0.0.1") is None
    limiter.record_success("b@example.com", "10.0.0.1")

    assert len(limiter._failures[("ip", "10.0.0.1")]) == 1
    assert len(limiter._failures[("email", "a@example.com")]) == 1
    assert ("email", "b@example.com") not in limiter._failures


def test_throttle_window_slides(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(throttle.time, "monotonic", lambda: clock[0])
    limiter = throttle.LoginThrottle()
    window = throttle.WINDOW.total_seconds()

    for _ in range(throttle.MAX_FAILURES_PER_EMAIL):
        assert limiter.retry_after("a@example.com", None) is None
        limiter.record_failure("a@example.com", None)
        clock[0] += 10
    assert limiter.retry_after("a@example.com", None) == round(window - 50)
    assert limiter.retry_after("b@example.com", None) is None

    clock[0] = 1000.0 + window
    assert limiter.retry_after("a@example.com", None) is None
    clock[0] += window
    assert limiter.retry_after("a@example.com", None) is None
    assert limiter._failures == {}


# --- Provisioning -----------------------------------------------------------


async def test_every_account_comes_from_provision_user(db: AsyncSession) -> None:
    identity = Identity(
        provider="local", subject="a@example.com", email="a@example.com", name="Ada"
    )

    with pytest.raises(HTTPException) as refused:
        await provision_user(db, identity)
    assert refused.value.status_code == 403
    with pytest.raises(LookupError):
        await provision_user(db, Identity("unknown", "a", "a@example.com", "Ada"))

    created = await provision_user(db, identity, {"password": PASSWORD})
    again = await provision_user(db, identity)
    await db.commit()

    assert again.id == created.id
    assert (created.is_instance_admin, created.is_active) == (False, True)
    workspaces = await permissions.list_workspace_access(db, Principal(user_id=created.id))
    assert [access.role for access in workspaces] == [Role.OWNER]

    created.is_active = False
    await db.commit()
    with pytest.raises(HTTPException) as deactivated:
        await provision_user(db, identity)
    assert deactivated.value.status_code == 403
