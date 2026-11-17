"""The ``syna`` command line. Commands are tested through their functions: ``main`` only
parses arguments and runs them in a session."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli
from syna.auth.models import User, UserSession
from syna.config import get_settings
from syna.instance import setup

from .conftest import PASSWORD, Api, World


async def test_reset_password_replaces_it_and_ends_sessions(
    api: Api, db: AsyncSession, world: World
) -> None:
    message = await cli.reset_password(db, " Editor@Example.com ", "a-brand-new-password")
    await db.commit()

    assert world.editor.email in message
    assert (await world.editor.client.get("/auth/me")).status_code == 401
    assert (
        await db.scalar(select(UserSession.id).where(UserSession.user_id == world.editor.id))
        is None
    )
    client = api.client()
    old = await client.post("/auth/login", json={"email": world.editor.email, "password": PASSWORD})
    new = await client.post(
        "/auth/login", json={"email": world.editor.email, "password": "a-brand-new-password"}
    )
    assert (old.status_code, new.status_code) == (401, 200)
    [event] = await api.audit(world.owner, action="user.reset_password")
    assert event["actor"] is None
    assert event["metadata"] == {"email": world.editor.email, "via": "cli"}


async def test_reset_password_reports_bad_input(db: AsyncSession, world: World) -> None:
    with pytest.raises(cli.CommandError, match="at least 8"):
        await cli.reset_password(db, world.editor.email, "short")
    with pytest.raises(cli.CommandError, match="No account"):
        await cli.reset_password(db, "nobody@example.com", "a-brand-new-password")


async def test_promote_makes_an_instance_admin(api: Api, db: AsyncSession, world: World) -> None:
    first = await cli.promote(db, world.editor.email)
    second = await cli.promote(db, world.editor.email)
    await db.commit()

    assert "is now an instance admin" in first
    assert "already" in second
    assert await db.scalar(select(User.is_instance_admin).where(User.id == world.editor.id))
    assert (await world.editor.client.get("/instance/users")).status_code == 200
    [event] = await api.audit(world.owner, action="user.grant_instance_admin")
    assert event["metadata"] == {"email": world.editor.email, "via": "cli"}


async def test_setup_token_command(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "SYNA_SETUP_TOKEN" in await cli.setup_token(db)

    with monkeypatch.context() as patch:
        patch.setattr(get_settings(), "setup_token", None)
        token = await cli.setup_token(db)
        assert await setup.verify_setup_token(db, token)
        # Only the hash is stored: every call prints a new token, and the old one stops working.
        replaced = await cli.setup_token(db)
        assert replaced != token
        assert await setup.verify_setup_token(db, replaced)
        assert not await setup.verify_setup_token(db, token)
    await db.rollback()

    await api.setup()
    with pytest.raises(cli.CommandError, match="already set up"):
        await cli.setup_token(db)


def test_command_line_arguments() -> None:
    parser = cli._parser()

    assert parser.parse_args(["admin", "setup-token"]).command == "setup-token"
    assert parser.parse_args(["admin", "promote", "a@example.com"]).email == "a@example.com"
    assert (
        parser.parse_args(["admin", "reset-password", "a@example.com"]).command == "reset-password"
    )
    with pytest.raises(SystemExit):
        parser.parse_args(["admin", "unknown"])
