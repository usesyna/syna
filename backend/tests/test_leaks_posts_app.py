"""The leak walk over the POST routes that read, with the token of the Syna app."""

from .ask_support import FakeChat
from .leak_walk import chat, company, in_the_app, scene, walk_posts
from .leak_world import LeakWorld
from .test_claude_code import api

__all__ = ["api", "chat", "company", "scene"]


async def test_no_post_that_reads_shows_what_its_reader_may_not_read(
    company: LeakWorld, chat: FakeChat
) -> None:
    await walk_posts(await in_the_app(company), chat)
