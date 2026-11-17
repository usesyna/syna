"""The REST API of messaging: the routes of each area under one router."""

from fastapi import APIRouter

from syna.messaging.routes import conversations, messages

router = APIRouter(tags=["messaging"])
router.include_router(conversations.router)
router.include_router(messages.router)
