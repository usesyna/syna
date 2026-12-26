"""The REST API of messaging: the routes of each area under one router."""

from fastapi import APIRouter

from syna.messaging.routes import (
    assistant,
    bot_events,
    bots,
    calls,
    commands,
    conversations,
    drafts,
    emoji,
    gifs,
    global_messages,
    groups,
    guests,
    hooks,
    messages,
    presence,
    previews,
    reads,
    scheduled,
    search,
)

router = APIRouter(tags=["messaging"])
router.include_router(conversations.router)
router.include_router(global_messages.router)
router.include_router(messages.router)
router.include_router(reads.router)
router.include_router(drafts.router)
router.include_router(presence.router)
router.include_router(search.router)
router.include_router(guests.router)
router.include_router(scheduled.router)
router.include_router(emoji.router)
router.include_router(gifs.router)
router.include_router(groups.router)
router.include_router(bots.router)
router.include_router(bot_events.router)
router.include_router(commands.router)
router.include_router(hooks.router)
router.include_router(assistant.router)
router.include_router(previews.router)
router.include_router(calls.router)
