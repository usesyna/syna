"""The REST API of messaging: the routes of each area under one router."""

from fastapi import APIRouter

from syna.messaging.routes import (
    conversations,
    emoji,
    guests,
    messages,
    presence,
    reads,
    scheduled,
    search,
)

router = APIRouter(tags=["messaging"])
router.include_router(conversations.router)
router.include_router(messages.router)
router.include_router(reads.router)
router.include_router(presence.router)
router.include_router(search.router)
router.include_router(guests.router)
router.include_router(scheduled.router)
router.include_router(emoji.router)
