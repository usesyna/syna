"""Built-in project templates assembled from page templates and database presets, and the
plan of the templates saved from projects (``syna.templates.saved``)."""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from syna.databases.models import DatabaseViewLayout
from syna.databases.preset_catalog import PRESETS, DatabasePreset, Filter, Preset
from syna.databases.properties import PropertyType
from syna.databases.query import RELATIVE_DATES
from syna.pages import document
from syna.pages.template_catalog import BUILT_INS, Language
from syna.workspaces.schemas import ProjectTemplateId

Label = tuple[str, str]
DATABASE = "database"
AUTOMATIONS = "automations"


@dataclass(frozen=True)
class ProjectTemplate:
    name: Label
    description: Label
    # Built-in page templates, in order. The first one is the project's starting page.
    pages: tuple[str, ...]
    database: DatabasePreset | None = None


PROJECT_TEMPLATES: dict[ProjectTemplateId, ProjectTemplate] = {
    "client": ProjectTemplate(
        ("Client project", "Progetto cliente"),
        (
            "A one-pager, kickoff notes and a log of what you agree on.",
            "One-pager, verbale di kickoff e registro di ciò che concordate.",
        ),
        pages=("project", "meeting-notes"),
        database="decisions-log",
    ),
    "release": ProjectTemplate(
        ("Product release", "Release di prodotto"),
        (
            "A launch plan, the issues to close before go-live and a retrospective.",
            "Piano di lancio, segnalazioni da chiudere prima del go-live e retrospettiva.",
        ),
        pages=("launch", "retrospective"),
        database="issue-tracker",
    ),
    "planning": ProjectTemplate(
        ("Quarterly planning", "Pianificazione trimestrale"),
        (
            "Goals for the quarter with their key results and a review at the end.",
            "Obiettivi del trimestre con i risultati chiave e un bilancio finale.",
        ),
        pages=("project", "retrospective"),
        database="okrs",
    ),
}


class ProjectTemplatePageOut(BaseModel):
    id: str
    title: str
    sections: list[str] = Field(description="Headings the page starts with.")
    depth: int = Field(default=0, description="How deep the page sits in the tree.")
    position: int = Field(
        default=0, description="Its place in the tree, among the pages and the databases."
    )


class ProjectTemplateFieldOut(BaseModel):
    name: str
    type: PropertyType
    options: list[str]


class ProjectTemplateFilterOut(BaseModel):
    field: str = Field(description="Name of the field the view filters on.")
    operator: str = Field(description="A filter operator, such as `is_any_of`.")
    options: list[str] = Field(description="Names of the options the filter matches.")
    value: str | None = Field(
        description="A keyword the filter matches instead of options: `me` for the person "
        "viewing, or a relative date such as `today`."
    )
    end: str | None = Field(
        default=None,
        description="The second bound of a range (`between`, `overlaps`), `value` the first.",
    )
    literal_value: bool = Field(
        default=False,
        description="`value` is matched as it is written (text, a number, a date), not as a "
        "keyword.",
    )
    literal_end: bool = Field(
        default=False, description="`end` is matched as it is written, not as a keyword."
    )


class ProjectTemplateFilterGroupOut(BaseModel):
    join: Literal["and", "or"] = Field(description="Whether rows meet every condition or any.")
    conditions: list["ProjectTemplateFilterOut | ProjectTemplateFilterGroupOut"]


class ProjectTemplateViewOut(BaseModel):
    name: str
    layout: DatabaseViewLayout
    group: str | None = Field(description="Name of the field the view groups by.")
    date: str | None = Field(description="Name of the date field the view places rows by.")
    filter: ProjectTemplateFilterOut | ProjectTemplateFilterGroupOut | None = Field(
        description="The condition rows must meet."
    )


class ProjectTemplateDatabaseOut(BaseModel):
    title: str
    fields: list[ProjectTemplateFieldOut]
    views: list[ProjectTemplateViewOut]
    automations: list[str] = Field(description="Created paused.")
    rows: int = Field(default=0, description="Rows the database starts with.")
    estimate: bool = Field(
        default=False,
        description="Some rows, and the views that name them, come only where their sources "
        "are read: `rows` is the most the database starts with.",
    )
    conditional: bool = Field(
        default=False,
        description="Built from other content: shown as the plain table it starts as where "
        "the people of the new project do not read its sources; where they do, it comes with "
        "its own fields, views and rows.",
    )
    depth: int = Field(default=0, description="How deep the database sits in the tree.")
    position: int = Field(
        default=0, description="Its place in the tree, among the pages and the databases."
    )


class ProjectTemplateOut(BaseModel):
    id: ProjectTemplateId | str = Field(
        description="A built-in template, or the id of a template saved from a project."
    )
    scope: Literal["built_in", "workspace", "instance"] = "built_in"
    name: str
    description: str
    pages: list[ProjectTemplatePageOut]
    database: ProjectTemplateDatabaseOut | None
    databases: list[ProjectTemplateDatabaseOut] = Field(
        default_factory=list, description="The databases of a saved template, in tree order."
    )
    automations: list[str] = Field(
        default_factory=list, description="The rules of a saved template, created paused."
    )
    include_content: bool = Field(
        default=False, description="A saved template that brings text, rows and files."
    )
    files: int = 0


def optional_parts(template: ProjectTemplate) -> set[str]:
    database = {DATABASE, AUTOMATIONS} if template.database else set()
    return {*template.pages[1:], *database}


def _sections(body: str) -> list[str]:
    return [line[3:] for line in body.splitlines() if line.startswith("## ")]


def _filter(spec: Filter, preset: Preset, lang: int) -> ProjectTemplateFilterOut:
    key, operator, value = spec
    column = next(column for column in preset.columns if column.key == key)
    indexes = value if isinstance(value, list) else [value] if isinstance(value, int) else []
    return ProjectTemplateFilterOut(
        field=column.name[lang],
        operator=operator,
        options=[column.options[index][lang] for index in indexes],
        value=value if isinstance(value, str) else None,
    )


def _database(preset: Preset, lang: int) -> ProjectTemplateDatabaseOut:
    names = {column.key: column.name[lang] for column in preset.columns}
    return ProjectTemplateDatabaseOut(
        title=preset.name[lang],
        fields=[
            ProjectTemplateFieldOut(name=preset.title[lang], type=PropertyType.TITLE, options=[]),
            *(
                ProjectTemplateFieldOut(
                    name=column.name[lang],
                    type=column.type,
                    options=[option[lang] for option in column.options],
                )
                for column in preset.columns
            ),
        ],
        views=[
            ProjectTemplateViewOut(
                name=view.name[lang],
                layout=view.layout,
                group=names[view.group] if view.group else None,
                date=names[view.date] if view.date else None,
                filter=_filter(view.filter, preset, lang) if view.filter else None,
            )
            for view in preset.views
        ],
        automations=[suggestion.name[lang] for suggestion in preset.suggestions],
    )


def catalog(language: Language) -> list[ProjectTemplateOut]:
    lang = int(language == "it")
    result = []
    for key, template in PROJECT_TEMPLATES.items():
        result.append(
            ProjectTemplateOut(
                id=key,
                name=template.name[lang],
                description=template.description[lang],
                pages=[
                    ProjectTemplatePageOut(
                        id=page,
                        title=BUILT_INS[page][language][0],
                        sections=_sections(BUILT_INS[page][language][2]),
                    )
                    for page in template.pages
                ],
                database=_database(PRESETS[template.database], lang) if template.database else None,
            )
        )
    return result


def _headings(content: dict[str, Any] | None) -> list[str]:
    headings = []
    for node in document.nodes(content):
        if node.get("type") == "heading":
            text = "".join(
                child.get("text", "")
                for child in document.nodes(node)
                if child.get("type") == "text"
            ).strip()
            if text:
                headings.append(text)
    return headings


_DATES = frozenset({PropertyType.DATE, PropertyType.CREATED_TIME, PropertyType.LAST_EDITED_TIME})
_PEOPLE = frozenset({PropertyType.PERSON, PropertyType.CREATED_BY, PropertyType.LAST_EDITED_BY})


def _saved_filter(
    node: Any, properties: dict[str, dict[str, Any]], titles: dict[str, str]
) -> ProjectTemplateFilterOut | ProjectTemplateFilterGroupOut | None:
    """A saved view's filter as the plan names it, every condition with all its operands:
    options by name, rows or pages by title, and the bounds of a range."""
    if not isinstance(node, dict):
        return None
    for join in ("and", "or"):
        if join in node:
            conditions = [
                found
                for child in node.get(join) or []
                if (found := _saved_filter(child, properties, titles)) is not None
            ]
            if len(conditions) < 2:
                return conditions[0] if conditions else None
            return ProjectTemplateFilterGroupOut(join=join, conditions=conditions)
    if node.get("property") not in properties:
        return None
    prop = properties[node["property"]]
    options = {
        option.get("id"): option.get("name", "")
        for option in (prop.get("config") or {}).get("options", [])
        if isinstance(option, dict)
    }
    # Only the operand of a relation or a page condition names a row or a page.
    linked = prop.get("type") in (
        PropertyType.RELATION,
        PropertyType.PAGE,
        PropertyType.MENTION,
    )
    # Only a date condition reads a relative date, and a person condition `me`: any other
    # operand is matched as it is written.
    if prop.get("type") in _DATES:
        keywords = set(RELATIVE_DATES)
    elif prop.get("type") in _PEOPLE:
        keywords = {"me"}
    elif prop.get("type") == PropertyType.MENTION:
        keywords = {"@me"}
    else:
        keywords = set()
    value = node.get("value")
    named: list[str] = []
    operands: list[tuple[str | None, bool]] = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, str) and item in options:
            named.append(options[item])
        elif linked and isinstance(item, str) and item.lower() in titles:
            # A part whose title waits for the project to be made is not named.
            named.extend([titles[item.lower()]] if titles[item.lower()] else [])
        elif isinstance(item, bool):
            operands.append((str(item).lower(), True))
        elif item is not None:
            operands.append((str(item), item not in keywords))
    [(start, literal_start), (end, literal_end)] = [*operands, (None, False), (None, False)][:2]
    return ProjectTemplateFilterOut(
        field=prop.get("name", ""),
        operator=str(node.get("operator", "")),
        options=named,
        value=start,
        end=end,
        literal_value=literal_start,
        literal_end=literal_end,
    )


def _saved_database(
    node: dict[str, Any], depth: int, position: int, titles: dict[str, str]
) -> ProjectTemplateDatabaseOut:
    spec = node["database"]
    properties = spec["properties"]
    names = {prop["id"]: prop.get("name", "") for prop in properties}
    by_id = {prop["id"]: prop for prop in properties}
    return ProjectTemplateDatabaseOut(
        title=node["title"],
        fields=[
            ProjectTemplateFieldOut(
                name=prop.get("name", ""),
                type=prop["type"],
                options=[
                    option.get("name", "")
                    for option in (prop.get("config") or {}).get("options", [])
                    if isinstance(option, dict)
                ],
            )
            for prop in properties
        ],
        views=[
            ProjectTemplateViewOut(
                name=view["name"],
                layout=view["layout"],
                group=names.get(view["config"].get("group_by") or ""),
                date=names.get(view["config"].get("date_property") or ""),
                filter=_saved_filter(view["config"].get("filter"), by_id, titles),
            )
            for view in spec["views"]
        ]
        # A database whose views are all left out starts with a plain table.
        or [
            ProjectTemplateViewOut(
                name="Table", layout=DatabaseViewLayout.TABLE, group=None, date=None, filter=None
            )
        ],
        automations=[],
        rows=len(spec["rows"]),
        estimate=any(row.get("restricted") for row in spec["rows"]),
        conditional=bool(node.get("conditional")),
        depth=depth,
        position=position,
    )


def saved_plan(
    template_id: str,
    name: str,
    description: str,
    *,
    instance_wide: bool,
    include_content: bool,
    snapshot: dict[str, Any],
) -> ProjectTemplateOut:
    """What a project made from a saved template starts with, as the reader receives it."""
    depths: dict[str, int] = {}
    titles = {
        part["id"].lower(): part["title"]
        for node in snapshot.get("pages", [])
        for part in [node, *node.get("database", {}).get("rows", [])]
    }
    pages: list[ProjectTemplatePageOut] = []
    databases: list[ProjectTemplateDatabaseOut] = []
    for position, node in enumerate(snapshot.get("pages", [])):
        depth = depths[node["parent"]] + 1 if node["parent"] in depths else 0
        depths[node["id"]] = depth
        if "database" in node:
            databases.append(_saved_database(node, depth, position, titles))
            # The pages under a row sit under its database.
            depths.update((row["id"], depth + 1) for row in node["database"]["rows"])
        else:
            pages.append(
                ProjectTemplatePageOut(
                    id=node["id"],
                    title=node["title"],
                    sections=_headings(node.get("content")),
                    depth=depth,
                    position=position,
                )
            )
    return ProjectTemplateOut(
        id=template_id,
        scope="instance" if instance_wide else "workspace",
        name=name,
        description=description,
        pages=pages,
        database=None,
        databases=databases,
        automations=[rule["name"] for rule in snapshot.get("automations", [])],
        include_content=include_content,
        files=len(snapshot.get("files", {})),
    )
