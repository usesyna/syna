"""The workflows of Jira, from the descriptor a backup keeps for each: XML of OSWorkflow.

A descriptor has steps, one for each status, and actions, which are the transitions: some
belong to a step, some are shared by several (``common-actions``), some start from any
(``global-actions``). An action says where it leads in its ``results``, who may do it in
``restrict-to``, what it asks in ``validators`` and what it does after in ``post-functions``.

Nothing of it is ever run: a rule stays a name and its arguments, and ``jira.write`` knows
what some of them mean.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from syna.atlassian_import.archive import ArchiveRejected, Element, elements
from syna.atlassian_import.model import Transition, Workflow

# The workflow Jira has in itself: a project without a scheme follows it, and no backup has it.
BUILT_IN = "jira"
# A property of a step that says who has a permission while an issue is in its status:
# ``jira.permission.browse.group.1``, or of the sub-tasks of that issue with ``subtasks.``.
_PERMISSION = "jira.permission."
_SUBTASKS = "subtasks."
# The classes of ScriptRunner, of whatever version.
_SCRIPTS = ("com.onresolve.", "com.adaptavist.")

# No workflow of a person is longer, or has more transitions, with the rules and the statuses of
# each: one that has is broken.
MAX_LENGTH = 16 * 2**20
MAX_WEIGHT = 1_000_000

type Rule = dict[str, Any]
# Who a property of a step names, as (type, value): any of them. Empty: nobody.
type Named = tuple[tuple[str, str], ...]


@dataclass(slots=True)
class Descriptor:
    """A workflow, and what a model of it has no place for."""

    workflow: Workflow
    # Who may read an issue in a status, and its sub-tasks: only the statuses that say it.
    browse: dict[str, Named] = field(default_factory=dict)
    browse_subtasks: dict[str, Named] = field(default_factory=dict)
    # The other permissions a status takes away: "comment", "edit"... by status.
    permissions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Each rule that is a script, with the id of its transition.
    scripts: list[tuple[str, Rule]] = field(default_factory=list)
    # What could not be read: (reason, id of the action or of the step).
    problems: list[tuple[str, str]] = field(default_factory=list)


def _said_of_browse(key: str) -> tuple[bool, str] | None:
    """Of a property that says who browses: whether it is for the sub-tasks, and whom it names
    ("group.1"). A name for the permission that is not the usual one names nobody."""
    if not key.lower().startswith(_PERMISSION):
        return None
    rest = key[len(_PERMISSION) :]
    subtasks = rest.lower().startswith(_SUBTASKS)
    permission, _, whom = rest[len(_SUBTASKS) if subtasks else 0 :].partition(".")
    if not permission.lower().startswith("browse"):
        return None
    return subtasks, whom if permission == "browse" and whom else f"unknown.{rest}"


def _named(element: Element, group: str, name: str) -> Iterator[Element]:
    """The elements ``name`` inside the element ``group`` of this one."""
    inside = element.child(group)
    for child in inside.children if inside is not None else ():
        if child.name == name:
            yield child


def _metas(element: Element) -> dict[str, str]:
    return {
        child.get("name") or "": (child.text or "").strip()
        for child in element.children
        if child.name == "meta"
    }


def _rule(kind: str, element: Element) -> Rule:
    args = {
        child.get("name") or "": child.text or ""
        for child in element.children
        if child.name == "arg"
    }
    # Written by hand, it may stand on a line of its own.
    name = args.pop("class.name", "").strip()
    rule: Rule = {"kind": kind, "class": name or f"type:{element.get('type') or ''}", "args": args}
    if (element.get("negate") or "").strip().lower() == "true":
        rule["negate"] = True
    return rule


def _conditions(group: Element) -> list[Rule]:
    """The conditions of a group, all of which have to hold: an "or" is one of them, with the
    ways to satisfy it inside."""
    children: list[Rule] = []
    # Without a word on it, all: the stricter of the two.
    any_of = (group.get("type") or "").strip().upper() == "OR"
    for child in group.children:
        if child.name == "condition":
            children.append(_rule("condition", child))
        elif child.name == "conditions":
            inner = _conditions(child)
            if len(inner) > 1 and any_of:
                children.append({"kind": "condition", "match": "all", "children": inner})
            else:
                children.extend(inner)
    if any_of and len(children) > 1:
        return [{"kind": "condition", "match": "any", "children": children}]
    return children


def _all_conditions(element: Element) -> list[Rule]:
    groups = (child for child in element.children if child.name == "conditions")
    return [rule for group in groups for rule in _conditions(group)]


def _rules(element: Element, group: str, kind: str) -> list[Rule]:
    """Those of ``validators``, ``pre-functions`` or ``post-functions``."""
    return [_rule(kind, child) for child in _named(element, group, kind)]


def _single(rules: Iterable[Rule]) -> Iterator[Rule]:
    """The rules, with those inside a group one by one."""
    for rule in rules:
        if "children" in rule:
            yield from _single(rule["children"])
        else:
            yield rule


class _Reading:
    def __init__(self, name: str, root: Element) -> None:
        self.root = root
        # The status of each step.
        self.steps: dict[str, str] = {}
        self.transitions: list[Transition] = []
        self.weight = 0
        self.result = Descriptor(Workflow(name, (), None, ()))

    def read(self) -> Descriptor:
        steps = list(_named(self.root, "steps", "step"))
        for step in steps:
            self._step(step)
        initial = None
        for action in _named(self.root, "initial-actions", "action"):
            for step_id, _ in self._results(action):
                initial = initial or self.steps.get(step_id)
        for action in _named(self.root, "global-actions", "action"):
            self._action(action, None)
        self._shared(steps)
        for step in steps:
            status = self.steps.get(step.get("id") or "")
            if status is not None:
                for action in _named(step, "actions", "action"):
                    self._action(action, (status,))
        self.result.workflow = Workflow(
            name=self.result.workflow.name,
            # Two steps never have the same status in Jira; in a file they may.
            statuses=tuple(dict.fromkeys(self.steps.values())),
            initial=initial,
            transitions=tuple(self._unique()),
        )
        return self.result

    def _shared(self, steps: list[Element]) -> None:
        """The actions several steps have in common, once each, from all of them."""
        shared = {
            action.get("id") or "": action
            for action in _named(self.root, "common-actions", "action")
        }
        used: dict[str, list[str]] = {}
        for step in steps:
            status = self.steps.get(step.get("id") or "")
            if status is None:
                continue
            for action in _named(step, "actions", "common-action"):
                used.setdefault(action.get("id") or "", []).append(status)
        for action_id, sources in used.items():
            if action_id in shared:
                self._action(shared[action_id], tuple(dict.fromkeys(sources)))
            else:
                self.result.problems.append(("no_action", action_id))

    def _step(self, step: Element) -> None:
        step_id = step.get("id") or ""
        metas = _metas(step)
        status = metas.get("jira.status.id")
        if not status:
            self.result.problems.append(("no_status", step_id))
            if any(_said_of_browse(key) for key in metas):
                self.result.problems.append(("browse_unplaced", step_id))
            return
        self.steps[step_id] = status
        self._browse(status, metas, False, self.result.browse)
        self._browse(status, metas, True, self.result.browse_subtasks)
        others = {
            key.removeprefix(_PERMISSION).removeprefix(_SUBTASKS).split(".")[0]: None
            for key in metas
            if key.startswith(_PERMISSION) and _said_of_browse(key) is None
        }
        if others:
            self.result.permissions[status] = tuple(others)

    @staticmethod
    def _browse(status: str, metas: dict[str, str], subtasks: bool, into: dict[str, Named]) -> None:
        said = {
            found[1]: value
            for key, value in metas.items()
            if (found := _said_of_browse(key)) is not None and found[0] is subtasks
        }
        if not said:
            return
        holders = tuple((key.split(".")[0], value) for key, value in sorted(said.items()))
        if any(kind == "denied" for kind, _ in holders):
            holders = ()
        # Two steps with one status that do not agree: nobody, rather than one of the two.
        into[status] = holders if into.get(status, holders) == holders else ()

    def _results(self, action: Element) -> Iterator[tuple[str, list[Rule]]]:
        """Where an action leads, with the rules of that way only: the ways that have a
        condition of their own come first, as they are tried in this order."""
        results = action.child("results")
        for result in results.children if results is not None else ():
            if result.name not in ("result", "unconditional-result"):
                continue
            rules = _all_conditions(result) if result.name == "result" else []
            rules += _rules(result, "validators", "validator")
            rules += _rules(result, "pre-functions", "function")
            rules += _rules(result, "post-functions", "function")
            # None: a split in parallel branches, which Jira never makes.
            yield (result.get("step") or "").strip(), rules

    def _action(self, action: Element, sources: tuple[str, ...] | None) -> None:
        action_id = action.get("id") or ""
        name = (action.get("name") or "").strip() or action_id
        restricted = action.child("restrict-to")
        rules = _all_conditions(restricted) if restricted is not None else []
        rules += _rules(action, "validators", "validator")
        rules += _rules(action, "pre-functions", "function")
        after = _rules(action, "post-functions", "function")
        found = False
        for number, (step, own) in enumerate(self._results(action)):
            transition_id = f"{action_id}#{number}" if number else action_id
            these = (*rules, *own, *after)
            if step == "-1":
                # Back to the status it starts from: one for each, as each has its own target.
                for status in dict.fromkeys(self.steps.values() if sources is None else sources):
                    self._add(Transition(transition_id, name, (status,), status, these))
            elif step in self.steps:
                self._add(Transition(transition_id, name, sources, self.steps[step], these))
            else:
                continue
            found = True
            self.result.scripts.extend(
                (transition_id, rule)
                for rule in _single(these)
                if rule["class"].startswith(_SCRIPTS)
            )
        if not found:
            self.result.problems.append(("no_target", action_id))

    def _add(self, transition: Transition) -> None:
        """Each way of an action has all the rules of the action, and starts from all the steps
        that have it: a short text can say very many."""
        self.weight += 1 + len(transition.rules) + len(transition.sources or ())
        if self.weight > MAX_WEIGHT:
            raise _broken("A workflow with too much in it")
        self.transitions.append(transition)

    def _unique(self) -> Iterator[Transition]:
        """Each id once: when several transitions share one, it is followed by the statuses
        each starts from."""
        times: dict[str, int] = {}
        for transition in self.transitions:
            times[transition.id] = times.get(transition.id, 0) + 1
        for transition in self.transitions:
            if times[transition.id] > 1 and transition.sources is not None:
                yield Transition(
                    f"{transition.id}@{'+'.join(transition.sources)}",
                    transition.name,
                    transition.sources,
                    transition.target,
                    transition.rules,
                )
            else:
                yield transition


def _broken(detail: str) -> ArchiveRejected:
    return ArchiveRejected("atlassian_import.workflow_broken", detail)


def read_descriptor(name: str, xml: str) -> Descriptor:
    """A workflow from its descriptor. ``ArchiveRejected`` when it is not one: its DTD is named
    and never fetched, and entities are refused (:func:`syna.atlassian_import.archive.elements`).
    """
    if len(xml) > MAX_LENGTH:
        raise _broken("A workflow with too much in it")
    root = next(elements(BytesIO(xml.strip().encode("utf-8", "replace")), depth=0), None)
    if root is None or root.name != "workflow":
        raise _broken("Not a workflow")
    return _Reading(name, root).read()


def _only(name: str, **args: str) -> Rule:
    return {
        "kind": "condition",
        "class": f"com.atlassian.jira.workflow.condition.{name}",
        "args": args,
    }


def built_in() -> Workflow:
    """The workflow of Jira itself, as its documentation describes it: the statuses it is made
    of cannot be deleted and always have these ids."""
    opened, progress, reopened, resolved, closed = "1", "3", "4", "5", "6"
    assignee = (_only("AllowOnlyAssignee"),)
    resolve = (_only("PermissionCondition", permissionKey="RESOLVE_ISSUES"),)
    close = (_only("PermissionCondition", permissionKey="CLOSE_ISSUES"),)
    working = (opened, progress, reopened)
    return Workflow(
        name=BUILT_IN,
        statuses=(opened, progress, resolved, reopened, closed),
        initial=opened,
        transitions=(
            Transition("4", "Start Progress", (opened, reopened), progress, assignee),
            Transition("301", "Stop Progress", (progress,), opened, assignee),
            Transition("5", "Resolve Issue", working, resolved, resolve),
            Transition("2", "Close Issue", working, closed, (*resolve, *close)),
            Transition("701", "Close Issue", (resolved,), closed, close),
            Transition("3", "Reopen Issue", (resolved, closed), reopened, resolve),
        ),
    )
