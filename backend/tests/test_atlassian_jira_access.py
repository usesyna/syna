"""Nobody reads here, of a Jira, what they could not read there: some projects made at random,
against who reads what as their own words say it, whatever way it is asked."""

import gzip
import io
import json
import random
import uuid
import zipfile
from dataclasses import dataclass, field

import pytest
from sqlalchemy import select

from syna.atlassian_import.models import AtlassianObject, AtlassianReader
from syna.config import get_settings
from syna.db import SessionLocal
from syna.pages import mirror

from .ask_support import FakeChat, ask, install_models
from .atlassian_api import act, analyzed, at_work, choose, outcomes, pages_of, read
from .atlassian_jira_support import (
    BUG,
    CONDITION,
    DONE,
    IN_PROGRESS,
    TASK,
    TO_DO,
    Jira,
    Move,
    Rule,
)
from .automation_support import run_due
from .conftest import Actor, World
from .search_support import run_jobs

PROJECTS, ISSUES = 4, 6
# Named by grants, roles, groups, levels and issues like anybody else, and readers of nothing.
SHUT_OUT = ("gone", "removed", "idle", "boss", "outside", "tardy")
type Holds = tuple[str, str | None]


@pytest.fixture(autouse=True)
def _at_work(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    with at_work(monkeypatch, tmp_path):
        yield


@dataclass
class Told:
    """What the test wrote in an issue, or on it for some of its readers."""

    words: list[str]
    readers: set[str]
    # What it is, of a name: of a version, of a board. Those who may read it may also not find it.
    of: str = ""


@dataclass
class Made:
    """A Jira and who reads each word of it, from what the test asked for and nothing else."""

    jira: Jira
    people: dict[str, str]
    projects: list[str]
    # Who could log in to that Jira: nobody else reads anything of it, whoever names them.
    entering: set[str]
    issues: dict[str, Told] = field(default_factory=dict)
    keys: dict[str, str] = field(default_factory=dict)
    # Of each issue, the key its text has.
    named: dict[str, str] = field(default_factory=dict)
    # Comments and work logs for a group or a role, by the issue they are on.
    kept: list[tuple[str, str, str, Told]] = field(default_factory=list)
    # The names of the sprints and of the security levels, by who reads an issue of theirs.
    shared: list[Told] = field(default_factory=list)
    # The names of all that is around the issues, with the most people who may read each.
    names: list[Told] = field(default_factory=list)

    def told(self) -> list[Told]:
        return [*self.contents(), *self.names]

    def contents(self) -> list[Told]:
        return [*self.issues.values(), *(one for *_, one in self.kept), *self.shared]

    def readable(self, person: str) -> set[str]:
        return {word for one in self.told() if person in one.readers for word in one.words}

    def about(self, words: set[str]) -> list[tuple[str, str]]:
        """What words are of, to say it when somebody reads one too many."""
        return [
            (one.of or f"content {one.words.index(word)}", word)
            for one in self.told()
            for word in one.words
            if word in words
        ]

    def named_to(self, person: str) -> list[tuple[str, str]]:
        """The issues they read whose text names another, whoever reads that one."""
        return [(id, key) for id, key in self.named.items() if person in self.issues[id].readers]


@dataclass
class Case:
    """An issue, and who is who in it."""

    everybody: list[str]
    applications: dict[str, set[str]]
    groups: dict[str, set[str]]
    roles: dict[str, set[str]]
    lead: str
    reporter: str
    assignee: str | None
    partner: str | None
    squad: str | None

    def of(self, holders: list[Holds]) -> set[str]:
        return {person for holder in holders for person in self._one(*holder) if person}

    def always(self, holders: list[Holds]) -> set[str]:
        """Of them, those who are the same for every issue."""
        issue = ("reporter", "assignee", "userCF", "groupCF")
        return self.of([one for one in holders if one[0] not in issue])

    def _one(self, kind: str, value: str | None) -> set[str | None]:
        match kind:
            case "group":
                # Without a name it is anyone, also without logging in.
                return {*self.groups[value.lower()]} if value else {*self.everybody}
            case "projectrole":
                return {*self.roles[value]}
            case "user":
                return {value}
            case "reporter":
                return {self.reporter}
            case "assignee":
                return {self.assignee}
            case "lead":
                return {self.lead}
            case "userCF":
                return {self.partner}
            case "groupCF":
                return {*self.groups[self.squad]} if self.squad else set()
            case "applicationRole":
                return {*self.applications[value]} if value else {*self.everybody}
        raise AssertionError(kind)


def _holder(
    draw: random.Random,
    people: list[str],
    groups: list[str],
    roles: list[str],
    person_field: str,
    group_field: str,
) -> Holds:
    return draw.choice(
        [
            ("group", draw.choice(groups)),
            ("projectrole", draw.choice(roles)),
            ("user", draw.choice(people)),
            ("reporter", None),
            ("assignee", None),
            ("lead", None),
            ("userCF", person_field),
            ("groupCF", group_field),
            # Whoever logs in, whoever has one application, anyone.
            ("applicationRole", None),
            ("applicationRole", draw.choice(["jira-software", "jira-servicedesk"])),
            ("group", None),
            # A name is the same in any case.
            ("group", draw.choice(groups).upper()),
        ]
    )


def _written(one: Holds, people: dict[str, str]) -> Holds:
    """As the scheme has it: a person by their key."""
    return (one[0], people[one[1] or ""] if one[0] == "user" else one[1])


def made(seed: int) -> Made:
    """Everything is drawn: who is in each group and role, what lets browse each project, the
    levels, and of each issue who reported it, who works on it and who its fields name."""
    draw = random.Random(seed)
    words = iter(f"zq{number:03}{draw.choice('bcdfgh')}xv" for number in range(1000))
    jira = Jira()
    # Those of ``SHUT_OUT`` have an account here too. "late" will, "far" never does.
    people = {
        "owner": jira.user("anna", "Anna", "owner@example.com"),
        "admin": jira.user("ada", "Ada", "admin@example.com"),
        "editor": jira.user("bruno", "Bruno", "editor@example.com"),
        "viewer": jira.user("carla", "Carla", "viewer@example.com"),
        "late": jira.user("lara", "Lara", "late@example.com"),
        "far": jira.user("furio", "Furio", "furio@example.com"),
        # Of another application than the others.
        "agent": jira.user("agnese", "Agnese", "agent@example.com"),
        # Switched off, and removed: of who was, only a key is left.
        "gone": jira.user("dino", "Dino", "gone@example.com", active=False),
        "removed": jira.user("remo", "Remo", "removed@example.com", directory=None),
        # Active, and in no group that gives access to Jira. The second runs it.
        "idle": jira.user("ida", "Ida", "idle@example.com"),
        "boss": jira.user("bice", "Bice", "boss@example.com"),
        "tardy": jira.user("tito", "Tito", "tardy@example.com"),
        # Active in a directory that is switched off, in a group that gives access there.
        "outside": jira.user(
            "olga",
            "Olga",
            "outside@example.com",
            directory=jira.directory(2, "Partners", active=False),
        ),
    }
    everybody = list(people)
    licensed = {
        "jira-software": {"owner", "admin", "editor", "viewer", "late", "far", "gone"},
        "jira-servicedesk": {"agent", "viewer"},
    }
    jira.group("Jira-Users", [people[one] for one in sorted(licensed["jira-software"])])
    jira.group("Agents", [people[one] for one in sorted(licensed["jira-servicedesk"])])
    jira.group("Jira-Users", [people["outside"]], directory=2)
    jira.group("Runs-It", [people["boss"]])
    jira.add("GlobalPermissionEntry", permission="ADMINISTER", group_id="Runs-It")
    # Written in another case than the group.
    jira.application("jira-software", "jira-users")
    jira.application("jira-servicedesk", "AGENTS")
    entering = set().union(*licensed.values()) - set(SHUT_OUT)
    groups = {next(words): set(draw.sample(everybody, draw.randint(2, 5))) for _ in range(4)}
    for name, members in groups.items():
        # Who was removed is in no group any more, and those of a directory in none of another.
        members -= {"removed", "outside"}
        jira.group(name, [people[one] for one in sorted(members)])
    role_names = [next(words) for _ in range(3)]
    roles = [jira.role(name) for name in role_names]
    # Jira tells which group or role a comment is for to who reads it, and who may read an issue
    # or move it to nobody.
    called = {name: Told([name], set(), "group") for name in groups}
    called |= {
        role: Told([name], set(), "role") for role, name in zip(roles, role_names, strict=True)
    }
    person_field = jira.custom_field("Partner", "userpicker")
    group_field = jira.custom_field("Squad", "grouppicker")
    said = jira.custom_field("Said", "textarea")
    sprint_field = jira.custom_field("Sprint", "com.pyxis.greenhopper.jira:gh-sprint")
    jira.custom_field("Epic link", "com.pyxis.greenhopper.jira:gh-epic-link")
    since = jira.custom_field("Since", "version")
    about = jira.custom_field("About", "project")
    reason = jira.custom_field("Reason", "select")
    choices = (everybody, list(groups), roles, person_field, group_field)
    query = jira.filter("Everything", "ORDER BY Rank", owner=people["owner"])
    board = jira.board("Everything", {"To do": ["1"]}, filter=query)
    names = [next(words) for _ in range(2)]
    sprints = {jira.sprint(name, board=board): Told([name], set()) for name in names}
    found = Made(jira, people, [], entering)
    found.names += called.values()
    ids: list[str] = []
    for number in range(PROJECTS):
        lead = draw.choice(everybody)
        # Whoever reads an issue of a project may read what the project has.
        its = [Told([next(words)], set(), "project")]
        project = jira.project(f"P{number}", its[0].words[0], lead=people[lead])
        found.projects.append(project)
        versions, components, reasons = [], [], []
        # The field has other options in each project.
        context = jira.add("FieldConfiguration", name="Reason", fieldid=reason)
        for place in range(2):
            its += [Told([next(words)], set(), of) for of in ("version", "component", "option")]
            version, component, option = (one.words[0] for one in its[-3:])
            versions.append(jira.version(project, version))
            components.append(jira.component(project, component))
            option = jira._option(reason.removeprefix("customfield_"), context, option, place)
            reasons.append(option)
        in_role: dict[str, set[str]] = {role: set() for role in roles}
        for role in roles:
            one, name = draw.choice(everybody), draw.choice(list(groups))
            if draw.random() < 0.6:
                jira.actor(project, role, user=people[one])
                in_role[role].add(one)
            if draw.random() < 0.5:
                jira.actor(project, role, group=name)
                in_role[role] |= groups[name]

        browse = [_holder(draw, *choices) for _ in range(draw.randint(1, 3))]
        for one in browse:
            jira.permit(project, "BROWSE_PROJECTS", *_written(one, people))
        jira.permit(project, "EDIT_ISSUES", "group", draw.choice(list(groups)))
        # Who runs a project reads there only what a grant to browse lets them.
        jira.permit(project, "ADMINISTER_PROJECTS", "user", people["viewer"])
        levels = {}
        its += [Told([next(words)], set(), of) for of in ("workflow", "transition")]
        only = (
            Rule(f"{CONDITION}UserInGroupCondition", {"group": draw.choice(list(groups))}),
            Rule(f"{CONDITION}InProjectRoleCondition", {"jira.projectrole.id": draw.choice(roles)}),
        )
        flow = jira.workflow(
            its[-2].words[0],
            [TO_DO, IN_PROGRESS, DONE],
            [Move("11", its[-1].words[0], (TO_DO,), DONE, conditions=(draw.choice(only),))],
            projects=[project],
        )
        # That of the bugs starts elsewhere: what says so has a name too.
        its += [Told([next(words)], set(), of) for of in ("workflow", "transition")]
        bugs = jira.workflow(
            its[-2].words[0],
            [IN_PROGRESS, DONE],
            [Move("21", its[-1].words[0], None, DONE, conditions=(draw.choice(only),))],
            projects=[project],
            types=[BUG],
        )
        viewers: set[str] = set()
        named: dict[str, Told] = {}
        for _ in range(2):
            name = next(words)
            holders = [_holder(draw, *choices) for _ in range(draw.randint(0, 2))]
            level = jira.level(project, name, *(_written(one, people) for one in holders))
            levels[level], named[level] = holders, Told([name], set())
        for number in range(ISSUES):
            bug = number % 3 == 0
            reporter, assignee = draw.choice(everybody), draw.choice([None, *everybody])
            partner, squad = draw.choice([None, *everybody]), draw.choice([None, *groups])
            level = draw.choice([None, *levels])

            case = Case(
                everybody, licensed, groups, in_role, lead, reporter, assignee, partner, squad
            )
            readers = case.of(browse) & (case.of(levels[level]) if level else set(everybody))
            readers &= entering
            viewers |= readers | (case.always(browse) & entering)
            if level:
                named[level].readers |= readers
            one = Told([next(words) for _ in range(9)], readers)
            fields = {
                said: f"said {one.words[5]}",
                since: draw.choice(versions),
                reason: draw.choice(reasons),
            }
            if draw.random() < 0.5:
                fields[about] = draw.choice(found.projects)
            if partner:
                fields[person_field] = people[partner]
            if squad:
                fields[group_field] = squad
                called[squad].readers |= readers
            other = draw.choice(list(found.keys)) if found.keys else "nothing"
            if draw.random() < 0.5:
                sprint = draw.choice(list(sprints))
                fields[sprint_field] = [sprint]
                sprints[sprint].readers |= readers
            issue = jira.issue(
                project,
                f"Issue {one.words[0]}",
                by=people[reporter],
                assignee=people[assignee] if assignee else None,
                level=level,
                description=f"It is about {one.words[1]}, see {other}.",
                fields=fields,
                labels=[one.words[6]],
                environment=f"On {one.words[7]}, as [{other}]",
                components=[draw.choice(components)],
                fix_versions=[draw.choice(versions)],
                epic=draw.choice([None, *ids]),
                parent=draw.choice([None, *ids]),
                type=BUG if bug else TASK,
                status=IN_PROGRESS if bug else TO_DO,
                workflow=bugs if bug else flow,
            )
            jira.remote_link(issue, f"https://example.com/{issue}", f"Read {one.words[8]}")
            jira.comment(issue, f"I think {one.words[2]}", by=people[reporter])
            jira.change(issue, ("summary", one.words[3], "Issue"), by=people[reporter])
            jira.attach(issue, f"{one.words[4]}.txt", b"some words", by=people[reporter])
            found.issues[issue] = one
            found.keys[jira.key(issue)] = issue
            found.named[issue] = other
            for kind in ("comment", "worklog"):
                word = next(words)
                if draw.random() < 0.5:
                    name = draw.choice(list(groups))
                    whom, those = {"group": name}, groups[name]
                else:
                    role = draw.choice(roles)
                    whom, those = {"role": role}, in_role[role]
                if kind == "comment":
                    jira.comment(issue, f"Only you: {word}", by=people[reporter], **whom)
                else:
                    jira.worklog(issue, 60, by=people[reporter], note=f"Did {word}", **whom)
                holder = next(iter(whom.values()))
                called[holder].readers |= readers & those
                found.kept.append((issue, kind, holder, Told([word], readers & those)))
            if ids and draw.random() < 0.7:
                jira.link(draw.choice(ids), issue)
            ids.append(issue)
        found.shared += named.values()
        for one in its:
            # The name of a workflow is for who runs Jira.
            if one.of != "workflow":
                one.readers |= viewers
        found.names += its
        # A filter, and a board on it, are for who made it and for those it is shared with.
        for _ in range(2):
            owner, name = draw.choice(everybody), draw.choice(list(groups))
            shares, those = draw.choice(
                [
                    ([], set()),
                    ([{"type": "loggedin"}], entering),
                    ([{"type": "group", "param1": name}], groups[name]),
                    ([{"type": "project", "param1": project}], viewers),
                ]
            )
            one = Told([next(words) for _ in range(3)], entering & {owner, *those}, "filter")
            query = f"project = P{number} AND labels = {one.words[1]}"
            if draw.random() < 0.5:
                query = f"project = P{number}"
            query = jira.filter(one.words[0], query, owner=people[owner], shares=shares)
            jira.board(one.words[2], {"To do": [TO_DO], "Done": [DONE]}, filter=query)
            found.names.append(one)
    found.shared += sprints.values()
    return found


async def _get(actor: Actor, path: str, **params) -> str:
    response = await actor.client.get(path, params=params)
    assert response.status_code in (200, 404), (path, response.status_code, response.text)
    return response.text if response.status_code == 200 else ""


async def seen_by_opening(actor: Actor, world: World, targets: set[uuid.UUID]) -> str:
    """Everything the screens show who opens each project, database and page, and then what they
    get who knows the id of each page: all of them."""
    texts = []
    pages = await pages_of(actor, world.acme)
    for id in {*pages, *map(str, targets)}:
        texts += [
            await _get(actor, f"/pages/{id}"),
            await _get(actor, f"/pages/{id}/content"),
            await _get(actor, f"/pages/{id}/privacy"),
            await _get(actor, f"/pages/{id}/backlinks"),
            # Its columns with their options, its views and who may move a status.
            await _get(actor, f"/databases/{id}"),
            await _get(actor, f"/databases/{id}/views"),
            await _get(actor, f"/database-rows/{id}"),
            await _get(actor, f"/database-rows/{id}/changes"),
            await _get(actor, f"/database-rows/{id}/text"),
            await _get(actor, "/comment-threads", target_type="page", target_id=id, status="all"),
        ]
    for id, page in pages.items():
        if page["kind"] == "database":
            texts += await _database(actor, id)
    projects = json.loads(await _get(actor, f"/workspaces/{world.acme}/projects"))
    for one in projects:
        texts += [
            json.dumps(one),
            await _get(actor, f"/projects/{one['id']}/files", limit=100),
            await _get(actor, f"/projects/{one['id']}/attachments"),
        ]
    # A name is the same in any case.
    return "\n".join([json.dumps(pages), *texts]).lower()


async def _of_the_import(admin: Actor, there: Made, found: dict) -> None:
    """The review and the report, for an admin who may read nothing of what came in. They name
    what is set up there, the projects to choose, the groups to match and the workflows, which
    have no other id; and no word of what is in a project."""
    path = f"/atlassian-imports/{found['id']}"
    texts = [json.dumps(await read(admin, found))]
    if found["state"] == "analyzed":
        texts.append(await _get(admin, f"{path}/people", limit=100))
        for id in there.projects:
            texts.append(await _get(admin, f"{path}/places/{id}/readers", limit=100))
    else:
        texts.append(json.dumps(list((await outcomes(admin, found)).values())))
        texts.append(await _get(admin, f"{path}/report/totals"))
        texts.append(await _document(admin, f"{path}/parity"))
    assert all(texts)
    text = "\n".join(texts).lower()
    setup = ("project", "group", "workflow")
    known = {word for one in there.names if one.of in setup for word in one.words}
    seen = {word for one in there.told() for word in one.words if word in text}
    assert not seen - known, there.about(seen - known)


async def _document(actor: Actor, path: str) -> str:
    """A ZIP to download, as one text."""
    response = await actor.client.get(path)
    assert response.status_code == 200, response.text
    texts = []
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        for name in archive.namelist():
            data = archive.read(name)
            data = gzip.decompress(data) if name.endswith(".gz") else data
            texts += [name, data.decode(errors="replace")]
    return "\n".join(texts)


async def _database(actor: Actor, id: str) -> list[str]:
    """Each view of a database, with its counts: the same rows, and no more, in all of them."""
    texts, totals = [], set()
    views = json.loads(await _get(actor, f"/databases/{id}/views"))
    for view in [None, *(view["id"] for view in views)]:
        body = {"view_id": view, "limit": 100}
        response = await actor.client.post(f"/databases/{id}/query", json=body)
        assert response.status_code == 200, response.text
        found = response.json()
        texts.append(response.text)
        if view is None:
            counted = await actor.client.post(
                f"/databases/{id}/calculations", json={"calculations": {"title": "count"}}
            )
            assert counted.status_code == 200, counted.text
            totals |= {found["total"], len(found["rows"]), counted.json()["total"]}
            assert [one["value"] for one in counted.json()["results"]] == [found["total"]]
        elif found["groups"]:
            assert sum(group["count"] for group in found["groups"]) >= found["total"]
            assert found["total"] in totals
    assert len(totals) == 1
    return texts


async def remembered() -> None:
    """The memory takes in the pages in the minutes after: here at once."""
    async with SessionLocal() as session:
        while await mirror.backfill(session):
            await session.commit()
    await run_due()


async def searched(actor: Actor, word: str) -> bool:
    response = await actor.client.get("/search", params={"q": word})
    assert response.status_code == 200, response.text
    return word in json.dumps(response.json()["hits"])


async def exported(actor: Actor, world: World) -> str:
    response = await actor.client.post(f"/workspaces/{world.acme}/exports", json={})
    assert response.status_code == 201, response.text
    await run_jobs()
    export = json.loads(await _get(actor, f"/exports/{response.json()['id']}"))
    assert export["status"] == "ready", export
    return await _document(actor, f"/exports/{export['id']}/download")


@pytest.mark.parametrize("seed", [7, 10])
async def test_nobody_reads_more_than_there(api, world, db, monkeypatch, seed) -> None:
    chat = install_models(monkeypatch)
    there = made(seed)

    async def join(name: str) -> Actor:
        # One of them runs the workspace, and nobody of them is kept out by a level.
        role = "admin" if name == "idle" else "editor"
        return await api.join(
            world.owner, world.acme, f"{name}@example.com", role=role, clearance_rank=30
        )

    # Here before the import, which finds them, and after it, which could have waited for them.
    # The stranger is in the workspace, and nobody in that Jira.
    shut_out = {name: await join(name) for name in ("idle", "gone", "removed", "stranger")}
    agent = await join("agent")
    # Started by one who could not log in there: nobody else sees the review and the report.
    admin = shut_out["idle"]
    found = await analyzed(admin, world.acme, there.jira.zip(with_attachments=True))
    # At the lowest level: only who read it there keeps anybody out.
    places = {id: {"name": f"Place {n}", "level_rank": 0} for n, id in enumerate(there.projects)}
    found = await choose(admin, found, places=places)
    await _of_the_import(admin, there, found)
    await act(admin, found, "confirm")
    await run_jobs()
    found = await read(admin, found)
    assert found["state"] == "done", found["error"]
    everything = {word for one in there.told() for word in one.words}
    actors = {
        "owner": world.owner,
        "admin": world.admin,
        "editor": world.editor,
        "viewer": world.viewer,
        "agent": agent,
    }
    shut_out |= {name: await join(name) for name in ("boss", "outside", "tardy")}
    ids = {
        row.source_id: row.target_id
        for row in await db.execute(
            select(AtlassianObject.source_id, AtlassianObject.target_id).where(
                AtlassianObject.kind.in_(
                    ("issue", "sprint", "kept_comments", "database", "extra_page")
                )
            )
        )
    }
    await _whoever_could_come(admin, found, there)
    await _of_the_import(admin, there, found)
    assert await _get(world.owner, f"/atlassian-imports/{found['id']}") == ""
    await remembered()
    for name, actor in actors.items():
        await _reads_the_same(actor, world, there, name, ids, everything)
    for name, actor in shut_out.items():
        await _reads_nothing(actor, world, there, name, ids)
    waiting = set(await db.scalars(select(AtlassianReader.email)))
    assert waiting <= {f"{name}@example.com" for name in ("late", "furio")}
    await _asks(chat, actors | shut_out, there)
    # Who comes later finds what they read there, and only that.
    late = await api.join(world.owner, world.acme, "late@example.com", clearance_rank=0)
    await run_jobs()
    await _reads_the_same(late, world, there, "late", ids, everything)
    for name in ("owner", "admin"):
        text = await exported(actors[name], world)
        allowed = there.readable(name)
        given = {word for word in everything if word in text.lower()}
        assert not given - allowed, (name, there.about(given - allowed))
        # The rows and their text. What was said on them and their history no export has.
        rows = [one for one in there.issues.values() if name in one.readers]
        assert {word for one in rows for word in (*one.words[:2], one.words[5])} <= given, name


async def _reads_the_same(
    actor: Actor, world: World, there: Made, name: str, pages: dict[str, uuid.UUID], words: set[str]
) -> None:
    allowed = there.readable(name)
    text = await seen_by_opening(actor, world, set(pages.values()))
    seen = {word for word in words if word in text}
    assert not seen - allowed, (name, there.about(seen - allowed))
    allowed -= {word for one in there.names for word in one.words}
    lost = [
        (word, id, one.words.index(word), one.readers)
        for word in allowed - seen
        for id, one in [*there.issues.items(), *((k[:3], k[3]) for k in there.kept)]
        if word in one.words
    ]
    assert not allowed - seen, (name, lost)
    for id, key in there.named_to(name):
        # Whoever may open the other or not: the text is whole.
        response = await actor.client.get(f"/pages/{pages[id]}/content")
        assert key in response.json()["text"], (name, response.text)
    for one in there.issues.values():
        # The title, a comment.
        for word in (one.words[0], one.words[2]):
            assert not await searched(actor, word) or word in allowed, (name, word)
        assert await searched(actor, one.words[0]) == (one.words[0] in allowed), name
    for *_, one in there.kept:
        assert not await searched(actor, one.words[0]) or one.words[0] in allowed, name


async def _reads_nothing(
    actor: Actor, world: World, there: Made, name: str, pages: dict[str, uuid.UUID]
) -> None:
    """Who could not log in there: no page of the import opens, by any way to ask for it."""
    assert there.readable(name) == set()
    listed = await pages_of(actor, world.acme)
    assert not {str(id) for id in pages.values()} & listed.keys(), name
    for source_id, id in pages.items():
        for path in ("/pages/{}", "/pages/{}/content", "/database-rows/{}", "/databases/{}"):
            path = path.format(id)
            status = (await actor.client.get(path)).status_code
            assert status == 404, (name, path, source_id)
    for one in there.told():
        assert not await searched(actor, one.words[0]), (name, one.words[0])


async def _asks(chat: FakeChat, actors: dict[str, Actor], there: Made) -> None:
    """What the assistant is given to answer from is what who asks may read."""
    for name, actor in actors.items():
        allowed = there.readable(name)
        for told in random.Random(7).sample(list(there.issues.values()), 6 if allowed else 2):
            before = len(chat.requests)
            await ask(actor.client, f"What is {told.words[0]} about?", workspace_id=None)
            given = "\n".join(json.dumps(body) for body in chat.requests[before:])
            others = {w for one in there.told() for w in one.words} - allowed - {told.words[0]}
            assert not [word for word in others if word in given], name


async def _whoever_could_come(admin: Actor, found: dict, there: Made) -> None:
    """What nobody here could ever read stays out, and the report says so."""
    told = await outcomes(admin, found)
    for id, one in there.issues.items():
        outcome = told.get(("issue", id))
        gone = outcome is None or outcome["code"] == "access.nobody"
        assert gone == (not one.readers), (id, outcome)
