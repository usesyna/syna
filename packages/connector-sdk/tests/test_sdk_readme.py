"""The guide in the README must keep working: its example is executed here."""

import asyncio
import inspect
import re
import sys
import types
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
from syna_connector_sdk import ENTRY_POINT_GROUP
from syna_connector_sdk import testing as testing_module

README = Path(__file__).parent.parent / "README.md"
BLOCKS = re.findall(r"```python\n(.*?)```", README.read_text(), flags=re.DOTALL)


def block(first_line: str) -> str:
    return next(code for code in BLOCKS if code.startswith(first_line))


@pytest.mark.parametrize("code", BLOCKS)
def test_every_snippet_is_valid_python(code):
    compile(code, "README.md", "exec")


def test_the_first_connector_example_passes_its_own_tests(monkeypatch):
    connector_module = types.ModuleType("syna_connector_bookmarks")
    monkeypatch.setitem(sys.modules, "syna_connector_bookmarks", connector_module)
    exec(block("# src/syna_connector_bookmarks/__init__.py"), connector_module.__dict__)

    entry_point = EntryPoint(
        name="bookmarks",
        value="syna_connector_bookmarks:BookmarksConnector",
        group=ENTRY_POINT_GROUP,
    )
    monkeypatch.setattr(testing_module, "entry_points", lambda group: [entry_point])

    tests: dict = {"__name__": "test_bookmarks"}
    exec(block("# tests/test_bookmarks.py"), tests)

    functions = [value for name, value in tests.items() if name.startswith("test_")]
    assert len(functions) == 3
    for function in functions:
        asyncio.run(function())

    contract = tests["TestContract"]()
    checks = [name for name, _ in inspect.getmembers(contract) if name.startswith("test_")]
    assert len(checks) == 4
    for name in checks:
        getattr(contract, name)()
