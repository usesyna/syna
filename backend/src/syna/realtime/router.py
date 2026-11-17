"""The WebSocket endpoint of the event stream (the protocol is in ``syna.realtime``)."""

from fastapi import APIRouter, WebSocket

from syna.realtime.hub import hub, serve

router = APIRouter(tags=["realtime"])


@router.websocket("/realtime")
async def realtime_stream(websocket: WebSocket) -> None:
    await serve(websocket, hub)
