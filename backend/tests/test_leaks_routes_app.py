"""The leak walk over the routes inside the company, with the token of the Syna app."""

from .leak_walk import company, in_the_app, scene, walk_routes
from .leak_world import LeakWorld
from .test_claude_code import api

__all__ = ["api", "company", "scene"]


async def test_no_route_shows_what_its_reader_may_not_read(company: LeakWorld) -> None:
    await walk_routes(await in_the_app(company), shared=False)
