"""Secrets encryption and the startup check of the secret key."""

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto
from syna.config import get_settings
from syna.instance import settings as instance_settings
from syna.main import app, lifespan


@pytest.fixture
def other_secret_key(monkeypatch: pytest.MonkeyPatch):
    def switch() -> None:
        monkeypatch.setattr(get_settings(), "secret_key", SecretStr("another-secret-key"))

    return switch


def test_encrypted_values_round_trip_and_are_not_readable() -> None:
    token = crypto.encrypt("sk-live-123")

    assert "sk-live-123" not in token
    assert crypto.encrypt("sk-live-123") != token
    assert crypto.decrypt(token) == "sk-live-123"


def test_tampered_or_foreign_tokens_are_refused(other_secret_key) -> None:
    token = crypto.encrypt("sk-live-123")

    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(token[:-4] + "AAAA")
    other_secret_key()
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(token)


async def test_first_start_stores_a_canary_that_later_starts_check(db: AsyncSession) -> None:
    await crypto.verify_secret_key(db)
    await db.commit()
    canary = await instance_settings.get_value(db, crypto.CANARY_KEY)

    await crypto.verify_secret_key(db)

    assert canary is not None
    assert await instance_settings.get_value(db, crypto.CANARY_KEY) == canary


async def test_startup_refuses_a_secret_key_that_cannot_read_stored_secrets(
    db: AsyncSession, other_secret_key
) -> None:
    await crypto.verify_secret_key(db)
    await db.commit()
    other_secret_key()

    with pytest.raises(crypto.SecretKeyMismatch, match="SYNA_SECRET_KEY cannot decrypt"):
        async with lifespan(app):
            pass
