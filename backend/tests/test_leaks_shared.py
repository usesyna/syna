"""The leak walk over what is shared from outside, with a browser."""

from .leak_walk import company, scene, walk_routes
from .leak_world import LeakWorld
from .test_claude_code import api

__all__ = ["api", "company", "scene"]


async def test_no_route_shows_what_its_reader_may_not_read(company: LeakWorld) -> None:
    await walk_routes(company, shared=True)
