"""Every query that asks who reads a content row says whom the row is reserved to.

``permissions.content_visible`` takes the audience of a row only from who calls it: a call on a
table that has one, and does not pass it, shows what people keep for themselves or for some."""

import ast
from pathlib import Path

import syna
import syna.models
from syna.db import Base

SOURCES = Path(syna.__file__).parent
CHECKS = {"content_visible", "content_visible_in"}
# The calls without an audience on purpose, by file and function, with what stands for it.
ASIDE = {
    ("mcp/tools.py", "_visible_change_level"): "the level of a change, of pages already read",
    ("mcp/tools.py", "seen"): "the level a page was written at, of pages already read",
    (
        "messaging/access.py",
        "readable_conversations",
    ): "channels and members have rules of their own",
    ("pages/service.py", "_revision_visible"): "the level of a revision, beside its page",
    ("search/service.py", "seen"): "the level a page was written at, of items already read",
    ("skills/service.py", "_audited_skill"): "skills are never reserved to some people",
    ("workspaces/activity.py", "details"): "the level of a change, of pages already read",
}


def _reserved() -> set[str]:
    """The models whose rows may be reserved to an audience."""
    models = {mapper.class_.__name__: mapper for mapper in Base.registry.mappers}
    # Named as an argument in ``mcp/tools.py``: a page or a whiteboard.
    return {name for name, mapper in models.items() if "audience_id" in mapper.columns} | {"model"}


def _without_audience() -> set[tuple[str, str]]:
    reserved = _reserved()
    found = set()

    def look(node: ast.AST, path: str, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            tables = {
                arg.value.id
                for arg in node.args
                if isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name)
            }
            if (
                name in CHECKS
                and tables & reserved
                and all(keyword.arg != "audience_id" for keyword in node.keywords)
            ):
                found.add((path, function))
        for child in ast.iter_child_nodes(node):
            look(child, path, function)

    for file in SOURCES.rglob("*.py"):
        look(ast.parse(file.read_text()), str(file.relative_to(SOURCES)), "")
    return found


def test_who_reads_a_row_is_asked_with_its_audience() -> None:
    assert {"Page", "MemoryItem", "Attachment"} <= _reserved()
    assert _without_audience() == set(ASIDE)
