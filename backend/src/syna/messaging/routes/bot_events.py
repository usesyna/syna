"""The signed outgoing events of a bot: address, secret, pause, test and delivery log."""

from typing import Annotated

from fastapi import APIRouter, Query

from syna.auth.principal import SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import outgoing
from syna.messaging.integration_schemas import BotDeliveryOut, BotEventsOut, BotEventsUpdate
from syna.messaging.routes.bots import AdministeredBot

router = APIRouter()


@router.get("/bots/{bot_id}/events")
async def get_bot_events(bot: AdministeredBot) -> BotEventsOut:
    """Where the bot receives its signed events, and whether they are paused and why."""
    return outgoing.events_out(bot)


@router.put("/bots/{bot_id}/events", responses=responses(422))
async def configure_bot_events(
    payload: BotEventsUpdate,
    bot: AdministeredBot,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> BotEventsOut:
    """Send the events of the bot's conversations to this address, signed with a secret.

    The first time, the answer carries the secret, shown once. Requests carry
    `X-Syna-Delivery`, `X-Syna-Event`, `X-Syna-Timestamp` and `X-Syna-Signature`
    (`sha256=` and the hex HMAC-SHA256 of `<timestamp>.<raw body>` keyed with the
    secret); receivers refuse timestamps more than 300 seconds away from their clock.

    Needs a browser session and, with two-step verification on, a recent second step
    (`POST /auth/two-step/confirm`). A new address drops the events still waiting.
    """
    secret = await outgoing.configure(session, principal, bot, payload.url)
    await session.commit()
    return outgoing.events_out(bot, secret)


@router.delete("/bots/{bot_id}/events")
async def turn_off_bot_events(bot: AdministeredBot, session: SessionDep) -> BotEventsOut:
    """Stop sending events; the address and the secret are forgotten."""
    await outgoing.turn_off(session, bot)
    await session.commit()
    return outgoing.events_out(bot)


@router.post("/bots/{bot_id}/events/secret", responses=responses(409))
async def rotate_bot_events_secret(
    bot: AdministeredBot, principal: SessionPrincipalDep, session: SessionDep
) -> BotEventsOut:
    """A new signing secret, shown once: requests are signed with it from now on. Needs a
    browser session and a recent second step, as setting the address does."""
    secret = await outgoing.rotate_secret(session, principal, bot)
    await session.commit()
    return outgoing.events_out(bot, secret)


@router.post("/bots/{bot_id}/events/resume", responses=responses(409))
async def resume_bot_events(
    bot: AdministeredBot, principal: SessionPrincipalDep, session: SessionDep
) -> BotEventsOut:
    """Send events again after an automatic pause. What happened meanwhile is not sent.
    Needs a browser session."""
    await outgoing.resume(session, principal, bot)
    await session.commit()
    return outgoing.events_out(bot)


@router.post("/bots/{bot_id}/events/test", responses=responses(409))
async def send_bot_test_event(
    bot: AdministeredBot, principal: SessionPrincipalDep, session: SessionDep
) -> BotDeliveryOut:
    """Send a `ping` event now (`data`: `{"bot_id"}`), also while paused, and tell how it went.
    Needs a browser session."""
    delivery = await outgoing.send_test(session, principal, bot)
    await session.commit()
    return outgoing.delivery_out(delivery)


@router.get("/bots/{bot_id}/deliveries")
async def list_bot_deliveries(
    bot: AdministeredBot,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[BotDeliveryOut]:
    """The latest events sent to the bot, newest first: status, attempts, last answer code
    and error. Never their content."""
    deliveries = await outgoing.list_deliveries(session, bot, limit=limit)
    return [outgoing.delivery_out(delivery) for delivery in deliveries]
