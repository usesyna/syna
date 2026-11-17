"""Two-step verification: setting it up, signing in, recovery and workspace requirements."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli, crypto
from syna.auth import throttle, totp
from syna.auth.models import RecoveryCode, TwoStepChallenge, User, UserSession

from .conftest import PASSWORD, Actor, Api, World


class Clock:
    """The time step the server sees, pinned so that no test crosses a step boundary."""

    def __init__(self) -> None:
        self.step = int(datetime.now(UTC).timestamp()) // totp.PERIOD

    def advance(self, steps: int = 1) -> None:
        self.step += steps


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    pinned = Clock()
    monkeypatch.setattr(totp, "current_step", lambda now=None: pinned.step)
    return pinned


def code(secret: str, offset: int = 0) -> str:
    """A code of the current time step, or of a neighbouring one (still accepted)."""
    return totp.code_at(secret, totp.current_step() + offset)


async def enrol(actor: Actor) -> tuple[str, list[str]]:
    """Turn on two-step verification; returns the secret and the recovery codes."""
    started = await actor.client.post("/auth/two-step/setup", json={"password": PASSWORD})
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    enabled = await actor.client.post("/auth/two-step/enable", json={"code": code(secret)})
    assert enabled.status_code == 200, enabled.text
    return secret, enabled.json()["recovery_codes"]


async def password_step(client: AsyncClient, email: str) -> str:
    """Sign in with the password of an enrolled account; returns the challenge."""
    response = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert (response.status_code, response.json()["code"]) == (401, "auth.two_step_required")
    return response.json()["params"]["challenge"]


# --- Codes ------------------------------------------------------------------


def test_codes_follow_rfc_6238() -> None:
    # The SHA-1 test vectors of RFC 6238, appendix B (last six digits).
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32 of "12345678901234567890"
    vectors = {
        59: "287082",
        1111111109: "081804",
        1111111111: "050471",
        1234567890: "005924",
        2000000000: "279037",
        20000000000: "353130",
    }

    for seconds, expected in vectors.items():
        assert totp.code_at(secret, seconds // totp.PERIOD) == expected


def test_a_code_is_valid_one_step_around_now_and_after_the_last_one(clock: Clock) -> None:
    secret = totp.new_secret()
    step = clock.step

    assert totp.matching_step(secret, totp.code_at(secret, step)) == step
    assert totp.matching_step(secret, totp.code_at(secret, step - 1)) == step - 1
    assert totp.matching_step(secret, totp.code_at(secret, step + 1)) == step + 1
    assert totp.matching_step(secret, totp.code_at(secret, step + 2)) is None
    assert totp.matching_step(secret, totp.code_at(secret, step), after=step) is None
    assert totp.matching_step(secret, totp.code_at(secret, step + 1), after=step) == step + 1
    assert totp.matching_step(secret, "12345") is None
    assert totp.matching_step(secret, "abcdef") is None


# --- Life cycle -------------------------------------------------------------


async def test_two_step_life_cycle(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    status = await owner.client.get("/auth/two-step")
    assert status.json() == {"enabled": False, "enabled_at": None, "recovery_codes_left": 0}

    wrong = await owner.client.post("/auth/two-step/setup", json={"password": "not-it"})
    assert (wrong.status_code, wrong.json()["code"]) == (422, "auth.wrong_password")
    not_started = await owner.client.post("/auth/two-step/enable", json={"code": "123456"})
    assert (not_started.status_code, not_started.json()["code"]) == (
        409,
        "two_step.setup_not_started",
    )

    started = (await owner.client.post("/auth/two-step/setup", json={"password": PASSWORD})).json()
    secret = started["secret"]
    uri = urlparse(started["otpauth_uri"])
    assert (uri.scheme, uri.netloc, uri.path) == ("otpauth", "totp", "/Syna:owner@example.com")
    assert parse_qs(uri.query) == {
        "secret": [secret],
        "issuer": ["Syna"],
        "algorithm": ["SHA1"],
        "digits": ["6"],
        "period": ["30"],
    }
    # Stored encrypted, and not active yet: the password alone still signs in.
    stored = await db.scalar(select(User.totp_secret).where(User.id == owner.id))
    assert secret not in stored
    assert crypto.decrypt(stored) == secret
    assert (await api.client().post("/auth/login", json=_login(owner))).status_code == 200

    bad = await owner.client.post("/auth/two-step/enable", json={"code": code(secret, -5)})
    assert (bad.status_code, bad.json()["code"]) == (422, "auth.invalid_code")
    enabled = await owner.client.post("/auth/two-step/enable", json={"code": code(secret)})
    assert enabled.status_code == 200
    recovery_codes = enabled.json()["recovery_codes"]
    assert len(set(recovery_codes)) == totp.RECOVERY_CODE_COUNT
    stored_codes = set(await db.scalars(select(RecoveryCode.code_hash)))
    assert not stored_codes & set(recovery_codes)
    again = await owner.client.post("/auth/two-step/setup", json={"password": PASSWORD})
    assert (again.status_code, again.json()["code"]) == (409, "two_step.already_enabled")

    status = (await owner.client.get("/auth/two-step")).json()
    assert (status["enabled"], status["recovery_codes_left"]) == (True, 10)
    assert (await owner.client.get("/auth/me")).json()["user"]["two_step_enabled"] is True

    # Signing in now takes two steps.
    client = api.client()
    challenge = await password_step(client, owner.email)
    assert "syna_session" not in client.cookies
    signed_in = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret, 1)}
    )
    assert signed_in.status_code == 200
    assert signed_in.json()["user"]["email"] == owner.email
    assert (await client.get("/auth/me")).status_code == 200

    # Turning it off needs the password and a code.
    disable = {"password": PASSWORD, "code": code(secret, -1)}
    wrong_code = await owner.client.post("/auth/two-step/disable", json=disable)
    assert (wrong_code.status_code, wrong_code.json()["code"]) == (422, "auth.invalid_code")
    no_password = await owner.client.post(
        "/auth/two-step/disable", json={"password": "not-it", "code": recovery_codes[0]}
    )
    assert no_password.json()["code"] == "auth.wrong_password"
    off = await owner.client.post(
        "/auth/two-step/disable", json={"password": PASSWORD, "code": recovery_codes[0]}
    )
    assert off.status_code == 204
    assert await db.scalar(select(func.count()).select_from(RecoveryCode)) == 0
    assert await db.scalar(select(User.totp_secret).where(User.id == owner.id)) is None
    assert (await api.client().post("/auth/login", json=_login(owner))).status_code == 200
    off_again = await owner.client.post("/auth/two-step/disable", json=disable)
    assert (off_again.status_code, off_again.json()["code"]) == (409, "two_step.not_enabled")

    actions = [
        (event["action"], event["outcome"])
        for event in reversed(await api.audit(owner))
        if event["action"].startswith("two_step.")
    ]
    assert actions == [
        ("two_step.start_setup", "failure"),
        ("two_step.start_setup", "success"),
        ("two_step.enable", "failure"),
        ("two_step.enable", "success"),
        ("two_step.disable", "failure"),
        ("two_step.disable", "failure"),
        ("two_step.disable", "success"),
    ]
    [sign_in] = [
        event
        for event in await api.audit(owner, action="auth.sign_in")
        if event["metadata"].get("two_step")
    ]
    assert sign_in["metadata"] == {"two_step": "code"}


def _login(actor: Actor, password: str = PASSWORD) -> dict:
    return {"email": actor.email, "password": password}


async def test_wrong_password_of_an_enrolled_account_looks_like_an_unknown_one(
    api: Api, anonymous: AsyncClient
) -> None:
    owner = await api.setup()
    await enrol(owner)

    wrong = await anonymous.post("/auth/login", json=_login(owner, "not-the-password"))
    unknown = await anonymous.post(
        "/auth/login", json={"email": "nobody@example.com", "password": "not-the-password"}
    )

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


async def test_a_code_is_accepted_only_once(api: Api) -> None:
    owner = await api.setup()
    secret, _ = await enrol(owner)
    client = api.client()

    # The code that turned it on cannot sign in.
    challenge = await password_step(client, owner.email)
    replayed = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret)}
    )
    assert (replayed.status_code, replayed.json()["code"]) == (401, "auth.invalid_code")
    assert "syna_session" not in client.cookies

    fresh = {"challenge": challenge, "code": code(secret, 1)}
    assert (await client.post("/auth/login/two-step", json=fresh)).status_code == 200
    # Neither the code nor the challenge works a second time.
    other = api.client()
    second = await password_step(other, owner.email)
    again = await other.post("/auth/login/two-step", json={**fresh, "challenge": second})
    assert again.json()["code"] == "auth.invalid_code"
    used = await other.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret, -1)}
    )
    assert (used.status_code, used.json()["code"]) == (401, "auth.two_step_challenge_invalid")


async def test_a_recovery_code_signs_in_once(api: Api) -> None:
    owner = await api.setup()
    _, recovery_codes = await enrol(owner)
    client = api.client()

    # Case and separators do not matter.
    typed = recovery_codes[3].replace("-", "").upper()
    challenge = await password_step(client, owner.email)
    signed_in = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": f" {typed} "}
    )
    assert signed_in.status_code == 200
    [event] = [
        event
        for event in await api.audit(owner, action="auth.sign_in")
        if event["metadata"].get("two_step")
    ]
    assert event["metadata"] == {"two_step": "recovery_code", "recovery_codes_left": 9}

    other = api.client()
    challenge = await password_step(other, owner.email)
    reused = await other.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": recovery_codes[3]}
    )
    assert (reused.status_code, reused.json()["code"]) == (401, "auth.invalid_code")
    assert (await owner.client.get("/auth/two-step")).json()["recovery_codes_left"] == 9


async def test_recovery_codes_are_replaced_with_the_password_and_a_code(api: Api) -> None:
    owner = await api.setup()
    secret, old_codes = await enrol(owner)

    regenerated = await owner.client.post(
        "/auth/two-step/recovery-codes", json={"password": PASSWORD, "code": code(secret, 1)}
    )
    assert regenerated.status_code == 200
    new_codes = regenerated.json()["recovery_codes"]
    assert not set(new_codes) & set(old_codes)

    client = api.client()
    challenge = await password_step(client, owner.email)
    old = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": old_codes[0]}
    )
    assert old.json()["code"] == "auth.invalid_code"
    new = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": new_codes[0]}
    )
    assert new.status_code == 200
    [event] = await api.audit(owner, action="two_step.regenerate_recovery_codes")
    assert event["outcome"] == "success"


# --- Throttling and challenges ----------------------------------------------


async def test_wrong_codes_are_throttled_per_account(api: Api) -> None:
    owner = await api.setup()
    secret, _ = await enrol(owner)
    client = api.client()
    challenge = await password_step(client, owner.email)

    for _ in range(throttle.MAX_FAILURES_PER_EMAIL):
        wrong = await client.post(
            "/auth/login/two-step", json={"challenge": challenge, "code": "000000"}
        )
        assert wrong.json()["code"] == "auth.invalid_code"
    blocked = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret, 1)}
    )
    assert (blocked.status_code, blocked.json()["code"]) == (429, "auth.throttled")
    assert int(blocked.headers["retry-after"]) > 0

    # A correct password does not give more guesses.
    fresh = await password_step(api.client(), owner.email)
    still = await client.post(
        "/auth/login/two-step", json={"challenge": fresh, "code": code(secret, 1)}
    )
    assert still.status_code == 429
    failures = [
        event
        for event in await api.audit(owner, action="auth.sign_in")
        if event["outcome"] == "failure"
    ]
    assert len(failures) == throttle.MAX_FAILURES_PER_EMAIL
    assert {event["metadata"]["reason"] for event in failures} == {"invalid_code"}


async def test_wrong_codes_are_throttled_per_address(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(throttle, "MAX_FAILURES_PER_IP", 3)
    owner = await api.setup()
    await enrol(owner)
    client = api.client()

    for _ in range(3):
        challenge = await password_step(client, owner.email)
        await client.post("/auth/login/two-step", json={"challenge": challenge, "code": "000000"})

    blocked = await client.post("/auth/login", json=_login(owner))
    assert blocked.status_code == 429


async def test_challenge_is_not_a_session_and_expires(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    secret, _ = await enrol(owner)
    client = api.client()
    challenge = await password_step(client, owner.email)

    assert "syna_session" not in client.cookies
    as_cookie = api.client(cookies={"syna_session": challenge})
    assert (await as_cookie.get("/auth/me")).status_code == 401
    as_bearer = api.client(headers={"Authorization": f"Bearer {challenge}"})
    assert (await as_bearer.get("/auth/me")).status_code == 401
    stored = await db.scalar(select(TwoStepChallenge.token_hash))
    assert stored != challenge

    await db.execute(
        update(TwoStepChallenge).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    expired = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret, 1)}
    )
    assert (expired.status_code, expired.json()["code"]) == (401, "auth.two_step_challenge_invalid")
    unknown = await client.post(
        "/auth/login/two-step", json={"challenge": "made-up", "code": code(secret, 1)}
    )
    assert unknown.json()["code"] == "auth.two_step_challenge_invalid"
    assert "syna_session" not in client.cookies


async def test_deactivation_or_a_new_password_cancels_a_challenge(
    api: Api, db: AsyncSession, world: World
) -> None:
    secret, _ = await enrol(world.editor)
    client = api.client()
    challenge = await password_step(client, world.editor.email)
    deactivated = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": False}
    )
    assert deactivated.status_code == 200
    late = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret, 1)}
    )
    assert late.json()["code"] == "auth.two_step_challenge_invalid"

    await world.owner.client.patch(f"/instance/users/{world.editor.id}", json={"is_active": True})
    challenge = await password_step(client, world.editor.email)
    await cli.reset_password(db, world.editor.email, "a-brand-new-password")
    await db.commit()
    late = await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret, 1)}
    )
    assert late.json()["code"] == "auth.two_step_challenge_invalid"


# --- Recent confirmation ----------------------------------------------------


async def test_sensitive_changes_need_a_recent_second_step(
    api: Api, db: AsyncSession, clock: Clock
) -> None:
    owner = await api.setup()
    secret, _ = await enrol(owner)
    # Turning it on counts as a confirmation.
    assert (await owner.client.post("/auth/tokens", json={"name": "fresh"})).status_code == 201

    await db.execute(
        update(UserSession).values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    token = await owner.client.post("/auth/tokens", json={"name": "late"})
    assert (token.status_code, token.json()["code"]) == (403, "auth.two_step_confirmation_required")
    password = await owner.client.post(
        "/auth/me/password", json={"current_password": PASSWORD, "new_password": "another-one"}
    )
    assert password.json()["code"] == "auth.two_step_confirmation_required"

    wrong = await owner.client.post("/auth/two-step/confirm", json={"code": "000000"})
    assert (wrong.status_code, wrong.json()["code"]) == (422, "auth.invalid_code")
    confirmed = await owner.client.post("/auth/two-step/confirm", json={"code": code(secret, 1)})
    assert confirmed.status_code == 204
    assert (await owner.client.post("/auth/tokens", json={"name": "late"})).status_code == 201
    password = await owner.client.post(
        "/auth/me/password", json={"current_password": PASSWORD, "new_password": "another-one"}
    )
    assert password.status_code == 204

    # A sign-in with the second step is a fresh confirmation.
    client = api.client()
    response = await client.post("/auth/login", json=_login(owner, "another-one"))
    challenge = response.json()["params"]["challenge"]
    clock.advance()
    await client.post(
        "/auth/login/two-step", json={"challenge": challenge, "code": code(secret, 1)}
    )
    assert (await client.post("/auth/tokens", json={"name": "after"})).status_code == 201


# --- Workspace requirement --------------------------------------------------


async def test_workspace_can_require_two_step_from_sessions_and_tokens(
    api: Api, world: World
) -> None:
    url = f"/workspaces/{world.acme}/settings"
    editor_token, _ = await api.token(world.editor)
    scoped_token, _ = await api.token(world.editor, workspace_id=world.acme)

    # Requiring it means satisfying it first.
    refused = await world.owner.client.patch(url, json={"require_two_step": True})
    assert (refused.status_code, refused.json()["code"]) == (409, "settings.two_step_not_set_up")
    await enrol(world.owner)
    required = await world.owner.client.patch(url, json={"require_two_step": True})
    assert (required.status_code, required.json()["require_two_step"]) == (200, True)
    [event] = await api.audit(world.owner, world.acme, action="workspace.change_settings")
    assert event["metadata"]["changes"] == {"require_two_step": {"from": False, "to": True}}

    # The editor is held out of Acme, with a code the interface can act on, and keeps Other.
    for client in (world.editor.client, editor_token, scoped_token):
        for path in (
            f"/workspaces/{world.acme}",
            f"/projects/{world.general}",
            f"/workspaces/{world.acme}/projects",
        ):
            held = await client.get(path)
            assert (held.status_code, held.json()["code"]) == (403, "workspace.two_step_required")
            assert held.json()["params"] == {"workspace_id": world.acme}
    me = (await world.editor.client.get("/auth/me")).json()
    assert world.acme not in [workspace["id"] for workspace in me["workspaces"]]
    assert world.other in [workspace["id"] for workspace in me["workspaces"]]
    assert me["workspaces_requiring_two_step"] == [{"id": world.acme, "name": "Acme"}]
    assert (await editor_token.get(f"/workspaces/{world.other}")).status_code == 200
    # Search and listings leave it out as well.
    listed = (await world.editor.client.get("/workspaces")).json()
    assert world.acme not in [workspace["id"] for workspace in listed]
    # A private project the editor cannot see stays hidden, two-step or not.
    secret_project = await world.editor.client.get(f"/projects/{world.secret}")
    assert secret_project.status_code == 404
    # Nothing changes for people outside the workspace.
    outsider = await world.outsider.client.get(f"/workspaces/{world.acme}")
    assert (outsider.status_code, outsider.json()["code"]) == (404, "workspace.not_found")

    # Once enrolled, sessions and tokens get back in.
    await enrol(world.editor)
    for client in (world.editor.client, editor_token, scoped_token):
        assert (await client.get(f"/workspaces/{world.acme}")).status_code == 200
    me = (await world.editor.client.get("/auth/me")).json()
    assert me["workspaces_requiring_two_step"] == []

    turned_off = await world.owner.client.patch(url, json={"require_two_step": False})
    assert turned_off.status_code == 200


async def test_only_owners_and_admins_change_the_requirement(world: World) -> None:
    url = f"/workspaces/{world.acme}/settings"

    editor = await world.editor.client.patch(url, json={"require_two_step": True})
    assert (editor.status_code, editor.json()["code"]) == (403, "permission.role_required")
    await enrol(world.admin)
    assert (await world.admin.client.patch(url, json={"require_two_step": True})).status_code == 200


# --- Recovery by the operator -----------------------------------------------


async def test_command_line_resets_two_step(api: Api, db: AsyncSession, world: World) -> None:
    await enrol(world.editor)

    message = await cli.reset_two_step(db, world.editor.email.upper())
    await db.commit()

    assert "is off" in message
    assert (await api.client().post("/auth/login", json=_login(world.editor))).status_code == 200
    assert await db.scalar(select(func.count()).select_from(RecoveryCode)) == 0
    [event] = await api.audit(world.owner, action="user.reset_two_step")
    assert event["actor"] is None
    assert event["metadata"] == {"email": world.editor.email, "via": "cli"}
    assert "already off" in await cli.reset_two_step(db, world.editor.email)
    with pytest.raises(cli.CommandError, match="No account"):
        await cli.reset_two_step(db, "nobody@example.com")
    assert cli._parser().parse_args(["admin", "reset-two-step", "a@example.com"]).email


async def test_instance_admin_resets_two_step_without_seeing_secrets(
    api: Api, world: World
) -> None:
    await enrol(world.editor)
    url = f"/instance/users/{world.editor.id}/two-step/reset"
    confirmation = {"password": PASSWORD}

    assert (await world.admin.client.post(url, json=confirmation)).status_code == 403
    users = (await world.owner.client.get("/instance/users")).json()
    assert next(u for u in users if u["id"] == str(world.editor.id))["two_step_enabled"] is True
    reset = await world.owner.client.post(url, json=confirmation)
    assert reset.status_code == 204
    assert reset.content == b""
    assert (await api.client().post("/auth/login", json=_login(world.editor))).status_code == 200
    [event] = await api.audit(world.owner, action="user.reset_two_step")
    assert event["metadata"] == {"email": world.editor.email, "ended_sessions": 1}
    missing = await world.owner.client.post(
        "/instance/users/00000000-0000-0000-0000-000000000000/two-step/reset", json=confirmation
    )
    assert (missing.status_code, missing.json()["code"]) == (404, "user.not_found")


async def test_an_instance_admin_cannot_reset_their_own_two_step(
    api: Api, db: AsyncSession, world: World
) -> None:
    await enrol(world.owner)
    await db.execute(
        update(UserSession).values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()

    own = f"/instance/users/{world.owner.id}/two-step/reset"
    for body in ({}, {"password": PASSWORD}):
        refused = await world.owner.client.post(own, json=body)
        assert (refused.status_code, refused.json()["code"]) == (403, "two_step.reset_own_account")
    status = (await world.owner.client.get("/auth/two-step")).json()
    assert status["enabled"] is True
    # So a sensitive change still needs the second step.
    token = await world.owner.client.post("/auth/tokens", json={"name": "late"})
    assert (token.status_code, token.json()["code"]) == (403, "auth.two_step_confirmation_required")


async def test_resetting_someone_else_needs_the_admins_own_confirmation_and_signs_them_out(
    api: Api, db: AsyncSession, world: World, clock: Clock
) -> None:
    secret, _ = await enrol(world.owner)
    await enrol(world.editor)
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.owner.id)
        .values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    url = f"/instance/users/{world.editor.id}/two-step/reset"

    async def refused(body: dict) -> tuple[int, str]:
        response = await world.owner.client.post(url, json=body)
        return response.status_code, response.json()["code"]

    assert await refused({}) == (403, "auth.reconfirmation_required")
    assert await refused({"password": "wrong-password"}) == (422, "auth.wrong_password")
    # The admin's own second step is due too: a code now, or a recent confirmation.
    assert await refused({"password": PASSWORD}) == (403, "auth.two_step_confirmation_required")
    assert await refused({"password": PASSWORD, "code": "000000"}) == (422, "auth.invalid_code")
    assert (await world.editor.client.get("/auth/me")).status_code == 200

    clock.advance()
    reset = await world.owner.client.post(url, json={"password": PASSWORD, "code": code(secret)})
    assert reset.status_code == 204, reset.text
    # Whoever held the person's sessions is signed out; the admin stays signed in.
    assert (await world.editor.client.get("/auth/me")).status_code == 401
    assert (await world.owner.client.get("/auth/me")).status_code == 200
    users = (await world.owner.client.get("/instance/users")).json()
    assert next(u for u in users if u["id"] == str(world.editor.id))["two_step_enabled"] is False


async def test_weakening_a_workspace_or_sign_in_needs_a_recent_second_step(
    api: Api, db: AsyncSession, world: World, clock: Clock
) -> None:
    secret, _ = await enrol(world.owner)
    settings_url = f"/workspaces/{world.acme}/settings"
    assert (
        await world.owner.client.patch(settings_url, json={"require_two_step": True})
    ).status_code == 200
    owner_token, _ = await api.token(world.owner)
    await db.execute(
        update(UserSession).values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    provider = {
        "name": "Acme SSO",
        "issuer": "https://login.example.com",
        "client_id": "syna",
        "client_secret": "secret",
        "allowed_domains": ["example.com"],
    }

    off = await world.owner.client.patch(settings_url, json={"require_two_step": False})
    assert (off.status_code, off.json()["code"]) == (403, "auth.two_step_confirmation_required")
    through_token = await owner_token.patch(settings_url, json={"require_two_step": False})
    assert (through_token.status_code, through_token.json()["code"]) == (
        403,
        "auth.session_required",
    )
    created = await world.owner.client.post("/instance/identity-providers", json=provider)
    assert (created.status_code, created.json()["code"]) == (
        403,
        "auth.two_step_confirmation_required",
    )
    # Other settings, and keeping the requirement on, need nothing more.
    unchanged = await world.owner.client.patch(
        settings_url, json={"require_two_step": True, "public_links_show_workspace": True}
    )
    assert unchanged.status_code == 200

    clock.advance()
    confirmed = await world.owner.client.post("/auth/two-step/confirm", json={"code": code(secret)})
    assert confirmed.status_code == 204
    created = await world.owner.client.post("/instance/identity-providers", json=provider)
    assert created.status_code == 201, created.text
    await db.execute(
        update(UserSession).values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    changed = await world.owner.client.patch(
        f"/instance/identity-providers/{created.json()['id']}", json={"allowed_domains": []}
    )
    assert changed.json()["code"] == "auth.two_step_confirmation_required"
    clock.advance()
    confirmed = await world.owner.client.post("/auth/two-step/confirm", json={"code": code(secret)})
    assert confirmed.status_code == 204
    off = await world.owner.client.patch(settings_url, json={"require_two_step": False})
    assert (off.status_code, off.json()["require_two_step"]) == (200, False)


async def test_handing_out_instance_administration_needs_a_recent_second_step(
    api: Api, db: AsyncSession, world: World, clock: Clock
) -> None:
    secret, _ = await enrol(world.owner)
    # A former admin, deactivated, and an ordinary account, deactivated.
    await db.execute(
        update(User)
        .where(User.id == world.admin.id)
        .values(is_instance_admin=True, is_active=False)
    )
    await db.execute(update(User).where(User.id == world.viewer.id).values(is_active=False))
    await db.execute(
        update(UserSession).values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    users = "/instance/users"

    async def refused(user_id, body: dict) -> None:
        response = await world.owner.client.patch(f"{users}/{user_id}", json=body)
        assert (response.status_code, response.json()["code"]) == (
            403,
            "auth.two_step_confirmation_required",
        )

    await refused(world.editor.id, {"is_instance_admin": True})
    await refused(world.admin.id, {"is_active": True})
    await refused(world.viewer.id, {"is_active": True, "is_instance_admin": True})
    listed = {user["id"]: user for user in (await world.owner.client.get(users)).json()}
    assert listed[str(world.editor.id)]["is_instance_admin"] is False
    assert listed[str(world.admin.id)]["is_active"] is False
    # Reactivating an ordinary account and taking the role away need nothing more.
    reactivated = await world.owner.client.patch(
        f"{users}/{world.viewer.id}", json={"is_active": True}
    )
    assert reactivated.status_code == 200, reactivated.text
    revoked = await world.owner.client.patch(
        f"{users}/{world.admin.id}", json={"is_instance_admin": False}
    )
    assert revoked.status_code == 200, revoked.text

    clock.advance()
    confirmed = await world.owner.client.post("/auth/two-step/confirm", json={"code": code(secret)})
    assert confirmed.status_code == 204
    granted = await world.owner.client.patch(
        f"{users}/{world.editor.id}", json={"is_instance_admin": True}
    )
    assert (granted.status_code, granted.json()["is_instance_admin"]) == (200, True)


async def test_an_admin_without_two_step_cannot_reset_another_admins(
    api: Api, db: AsyncSession, world: World
) -> None:
    await enrol(world.owner)
    await enrol(world.viewer)
    # A second admin who never turned two-step verification on.
    await db.execute(update(User).where(User.id == world.editor.id).values(is_instance_admin=True))
    await db.commit()

    owner = await world.editor.client.post(
        f"/instance/users/{world.owner.id}/two-step/reset", json={"password": PASSWORD}
    )
    assert (owner.status_code, owner.json()["code"]) == (403, "two_step.reset_admin_needs_two_step")
    status = await db.scalar(select(User.two_step_enabled_at).where(User.id == world.owner.id))
    assert status is not None
    # An ordinary account is still reset with the admin's password; the command line
    # remains the way back for a locked-out admin.
    viewer = await world.editor.client.post(
        f"/instance/users/{world.viewer.id}/two-step/reset", json={"password": PASSWORD}
    )
    assert viewer.status_code == 204, viewer.text
    assert "is off" in await cli.reset_two_step(db, world.owner.email)
