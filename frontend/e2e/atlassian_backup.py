"""Writes a small, invented backup of Confluence, with the writer the tests of the backend use.

    uv run --directory ../backend python ../frontend/e2e/atlassian_backup.py <file.zip>

Two spaces, both read by the group "staff": Ada and Sara are in it, Leo is not. One page of the
first is only for Ada.
"""

import sys
from pathlib import Path

# The tests of the backend are a package of its folder, where this runs.
sys.path.insert(0, str(Path.cwd()))

from tests.atlassian_support import FakeConfluence


def main(path: str) -> None:
    wiki = FakeConfluence()
    for username in ("ada", "sara", "leo"):
        wiki.user(username)
    wiki.group("staff", "ada", "sara")
    lab = wiki.space("LAB", "Laboratory", view=["group:staff"], by="ada")
    welcome = wiki.page(lab, "Welcome to the lab", "<p>Wear the goggles.</p>", by="ada")
    wiki.home(lab, welcome)
    wiki.comment(welcome, "<p>And the gloves.</p>", by="sara")
    salaries = wiki.page(lab, "Salaries", "<p>Few people</p>", parent=welcome, by="ada")
    wiki.restrict(salaries, "view", "user:ada")
    old = wiki.space("OLD", "Old plans", view=["group:staff"], by="ada")
    wiki.page(old, "A plan nobody followed", by="ada")
    Path(path).write_bytes(wiki.zip())


main(sys.argv[1])
