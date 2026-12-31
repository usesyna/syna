"""The part of the analysis that is of Jira (:mod:`syna.atlassian_import.analysis`): the projects,
the fields, the rules of the workflows, and what the apps left.

Every issue is planned by the function the import writes it with, as if each person of the source
with an address had an account here: who is in a workspace is not in a backup.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import partial
from typing import Any

from syna.atlassian_import.analysis import (
    NOWHERE,
    PAGE_WEIGHT,
    Foreseen,
    Options,
    Tally,
    Weight,
    Work,
    convert,
    file_foreseen,
    imagined,
    not_planned,
    spread,
    state_of,
)
from syna.atlassian_import.jira import plan as jira_plan
from syna.atlassian_import.jira.moves import _OWN, _last
from syna.atlassian_import.jira.plan import Context, Jira, ProjectPlan
from syna.atlassian_import.model import HolderKind, Issue, JiraBackup
from syna.atlassian_import.service import Place

# What a rule of Automation for Jira is made of, and what does the same in the automations of
# Syna. The names are those of the rules the app exports; one that is not here is for a person.
_PARTS: Mapping[str, str] = {
    "jira.issue.event.trigger:created": "row_created",
    "jira.issue.event.trigger:transitioned": "property_changed",
    "jira.issue.event.trigger:assigned": "property_changed",
    "jira.issue.field.changed": "property_changed",
    "jira.jql.scheduled": "schedule",
    "jira.manual.trigger.issue": "button_clicked",
    "jira.issue.condition": "filter",
    "jira.jql.condition": "filter",
    "jira.issue.edit": "set_properties",
    "jira.issue.assign": "set_properties",
    "jira.issue.transition": "set_properties",
    "jira.issue.create": "create_row",
    "jira.issue.create.subtasks": "create_row",
    "jira.issue.clone": "duplicate_row",
    "jira.issue.outgoing.email": "notify",
    "jira.issue.outgoing.webhook": "webhook",
}


def jira(
    backup: JiraBackup,
    where: Place,
    tally: Tally,
    options: Options,
    notify: Callable[[str], None],
) -> dict[str, Any]:
    # As if every project were chosen.
    projects = list(backup.projects())
    context = _context(backup, [project.id for project in projects], options)
    notify("Reading the issues")
    plans = jira_plan.plan_projects(backup, context)
    site = Jira(backup, context, plans)
    listed, restricted, issues, weight = [], 0, 0, Weight()
    for project in projects:
        plan, count = plans[project.id], 0
        for issue in backup.issues(project.id):
            count += 1
            restricted += issue.security_level_id is not None
            for file in backup.attachments(issue.id):
                weight.add(file.size, file.present)
        issues += count
        listed.append(
            {
                "id": project.id,
                "key": project.key,
                "name": project.name,
                "personal": False,
                "archived": project.archived,
                "elements": count,
            }
        )
        for one in _project(site, plan):
            tally.add(one)
    for one in jira_plan.around(site):
        tally.add(_foreseen(one, None))
    each = spread((one["elements"], partial(backup.issues, one["id"])) for one in listed)
    work = Work(_open, (context, plans), _issues)
    for issue in convert(where, backup, work, each, issues, tally, options, notify):
        for one in _only_read(site, issue):
            tally.add(one)
    return {
        "places": {
            "count": len(listed),
            "personal": 0,
            "archived": sum(one["archived"] for one in listed),
            "list": listed,
        },
        "fields": _fields(site),
        "rules": _rules(site),
        "automation": _automation(backup),
        "apps": _apps(backup),
        "readers": {
            "restricted": restricted,
            "everybody": sum(site.access(one.id).browse.always.everyone for one in projects),
            "fewer": _fewer(site, tally),
        },
        "disk": weight.disk(where, tally),
        "read": {"texts": issues, "converted": tally.converted},
    }


def _context(backup: JiraBackup, projects: list[str], options: Options) -> Context:
    from syna.config import get_settings

    return Context(
        workspace_id=NOWHERE,
        site=backup.base_url or "nowhere",
        levels=dict.fromkeys(projects, 0),
        **imagined(backup, options.accounts),
        max_file_bytes=get_settings().atlassian_import_max_attachment_mb * 2**20,
    )


# --- What becomes of each ---------------------------------------------------


def _foreseen(outcome: Any, place: str | None) -> Foreseen:
    return Foreseen(
        outcome.kind, outcome.source_id, state_of(outcome), outcome.code, place, outcome.detail
    )


def _project(site: Jira, plan: ProjectPlan) -> Iterator[Foreseen]:
    """A project and what is on it, but for its issues."""
    id = plan.project_id
    if not plan.comes:
        code = "access.untold" if site.access(id).untold else "access.nobody"
        yield Foreseen("project", id, "missing", code, id)
        return
    if site.access(id).public:
        yield Foreseen("project", id, "changed", "project.was_public", id)
    else:
        yield Foreseen("project", id, "same", None, id)
    # As in a report: of an element, the last thing said.
    said = {(one.kind, one.source_id): _foreseen(one, id) for one in plan.outcomes}
    yield from said.values()


def _open(backup: JiraBackup, context: Context, plans: Mapping[str, ProjectPlan]) -> Jira:
    return Jira(backup, context, plans)


def _issues(site: Jira, issues: list[Issue], each: bool) -> Tally:
    """What becomes of these issues, and of all that is on them."""
    tally = Tally(each=[] if each else None)
    for issue in issues:
        place = issue.project_id
        try:
            plan = jira_plan.plan(site, issue)
        except Exception as exc:
            tally.add(not_planned("issue", issue.id, place, exc))
            tally.converted += 1
            continue
        said = {(one.kind, one.source_id): _foreseen(one, place) for one in plan.outcomes}
        # What the writer adds once it wrote.
        for file in plan.files:
            one = file_foreseen(file, place)
            said[one.kind, one.source_id] = one
        for one in said.values():
            tally.add(one)
        tally.converted += 1
        tally.text_bytes += PAGE_WEIGHT * len(plan.page.get("state") or b"")
        tally.text_bytes += sum(len(repr(one["body"])) for one in plan.comments)
    return tally


def _only_read(site: Jira, issue: Issue) -> Iterator[Foreseen]:
    """An issue there was no time to plan: what is on it, as if all of it came as it is."""
    place, backup = issue.project_id, site.backup
    comes = issue.id in site.places
    state, code = ("same", None) if comes else ("missing", "access.nobody")
    yield Foreseen("issue", issue.id, state, code, place)
    for one in backup.comments(issue.id):
        yield Foreseen("issue_comment", one.id, state, code, place)
    for one in backup.worklogs(issue.id):
        if comes:
            yield Foreseen("worklog", one.id, "changed", "worklog.as_comment", place)
        else:
            yield Foreseen("worklog", one.id, state, code, place)
    for one in backup.attachments(issue.id):
        if comes and not one.present:
            yield Foreseen("attachment", one.id, "missing", "attachment.not_in_backup", place)
        else:
            yield Foreseen("attachment", one.id, state, code, place)
    for group in dict.fromkeys(one.group_id for one in backup.changes(issue.id)):
        yield Foreseen("change", group, state, code, place)
    for one in backup.remote_links(issue.id):
        yield Foreseen("link", f"remote:{one.id}", state, code, place)


# --- The fields, the rules and the apps -------------------------------------

_ORDER = ("missing", "changed", "same")


def _fields(site: Jira) -> list[dict[str, Any]]:
    """Each field with something in it, and the property it becomes. One used by several
    projects may become different things in each: what is said is the one furthest from the
    source."""
    found: dict[str, dict[str, Any]] = {}
    for plan in site.plans.values():
        columns = {column.key: column for column in plan.columns}
        for outcome in plan.outcomes:
            if outcome.kind != "field":
                continue
            key = outcome.source_id.partition(":")[2] or outcome.source_id
            field, column = site.fields.get(key), columns.get(key)
            name = field.name if field else column.name if column else key
            state = state_of(outcome)
            known = found.get(key)
            if known is not None and _ORDER.index(known["state"]) <= _ORDER.index(state):
                continue
            found[key] = {
                "name": name,
                "type": field.type if field else "",
                "state": state,
                "code": outcome.code,
                "into": column.type.value if column is not None else None,
            }
    return sorted(found.values(), key=lambda one: (_ORDER.index(one["state"]), one["name"]))


def _rules(site: Jira) -> list[dict[str, Any]]:
    """The conditions, validators and functions of the workflows the projects follow, by their
    class. What Jira does by itself at each transition is not one of them."""
    workflows = {one.name: one for one in site.backup.workflows()}
    there: Counter[tuple[str, str]] = Counter()
    left: Counter[tuple[str, str]] = Counter()
    for id, plan in site.plans.items():
        for name in {site.projects[id].workflows.get(one) for one in plan.used.types} - {None}:
            workflow = workflows.get(name or "")
            for transition in workflow.transitions if workflow is not None and plan.comes else ():
                there.update(rule for one in transition.rules for rule in _flat(one))
        for outcome in plan.outcomes:
            if outcome.kind == "transition" and "class" in outcome.detail:
                kind = (outcome.code or "").removeprefix("transition.").removesuffix("_left_out")
                left[kind, outcome.detail["class"]] += 1
    rows = []
    for (kind, name), count in there.items():
        if _last(name) in _OWN:
            continue
        gone = min(count, left[kind, name])
        for state, many in (("missing", gone), ("same", count - gone)):
            if many:
                code = f"transition.{kind}_left_out" if state == "missing" else None
                rows.append(
                    {"name": _last(name), "kind": kind, "count": many} | _state(state, code)
                )
    return sorted(rows, key=lambda one: (_ORDER.index(one["state"]), -one["count"], one["name"]))


def _state(state: str, code: str | None = None) -> dict[str, Any]:
    return {"state": state, "code": code}


def _flat(rule: Mapping[str, Any]) -> Iterator[tuple[str, str]]:
    if "match" in rule:
        for child in rule["children"]:
            yield from _flat(child)
    else:
        yield rule["kind"], rule["class"]


def _automation(backup: JiraBackup) -> dict[str, Any]:
    """The rules of Automation for Jira, and those a person can make again part by part with
    what Syna has. None is made by the import. ``scripts``: those of ScriptRunner."""
    parts: Counter[str] = Counter()
    rules = []
    for rule in getattr(backup, "automation_rules", tuple)():
        kinds = [str(part["type"]) for part in rule["components"] if part["type"]]
        parts.update(kinds)
        unknown = [kind for kind in dict.fromkeys(kinds) if kind not in _PARTS]
        ready = bool(kinds) and not unknown
        rules.append(
            {"name": rule["name"], "on": rule["state"] == "ENABLED", "ready": ready}
            | ({"stopped_by": unknown[:5]} if unknown else {})
        )
    listed = [
        {
            "type": kind,
            "count": count,
            "into": _PARTS.get(kind),
            **(_state("changed") if kind in _PARTS else _state("missing", "automation.no_equal")),
        }
        for kind, count in parts.most_common()
    ]
    scripts = [
        {"place": one["place"], "name": str(one["name"]), "at": one.get("transition_id")}
        for one in getattr(backup, "scripts", tuple)()
    ]
    return {
        "rules": len(rules),
        "ready": sum(one["ready"] for one in rules),
        "parts": listed,
        "list": sorted(rules, key=lambda one: (not one["on"], one["name"])),
        "scripts": len(scripts),
        "script_list": scripts,
    }


def _apps(backup: JiraBackup) -> list[dict[str, Any]]:
    """Those somebody installed: the hundred or so Jira itself is made of are not listed."""
    found: dict[str, dict[str, Any]] = {}
    for key, name, number in getattr(backup, "apps", tuple)():
        if not key.startswith(_BUNDLED):
            found[key] = {"key": key, "name": name, "version": number or ""}
    return sorted(found.values(), key=lambda one: one["name"].casefold())


_BUNDLED = (
    "com.atlassian.",
    "jira.",
    "org.apache.",
    "org.springframework.",
    "tac.jira.languages.",
)


# --- Who reads less ---------------------------------------------------------


def _fewer(site: Jira, tally: Tally) -> list[dict[str, Any]]:
    """Who will read less than today, and why. Nobody ever reads more."""
    active = [person for person in site.backup.people() if person.active]
    counts: Iterable[tuple[str, int | None, int | None]] = [
        ("readers.no_address", sum(site.people.address(p.key) is None for p in active), None),
        (
            "readers.anonymous",
            None,
            sum(
                any(
                    grant.permission == "BROWSE_PROJECTS"
                    and grant.holder.kind is HolderKind.ANONYMOUS
                    for grant in project.grants
                )
                for project in site.projects.values()
            ),
        ),
        ("readers.group_unknown", None, sum(not one.known for one in site.backup.groups())),
        ("readers.nobody", None, tally.reasons["issue", "missing", "access.nobody"]),
        (
            "readers.group_later",
            None,
            tally.reasons["restriction", "changed", "restriction.group_as_people"],
        ),
    ]
    return [
        {"code": code, "people": people, "items": items}
        for code, people, items in counts
        if people or items
    ]


__all__ = ["jira"]
