"""Built-in project templates assembled from page templates and database presets."""

from dataclasses import dataclass

from pydantic import BaseModel, Field

from syna.databases.models import DatabaseViewLayout
from syna.databases.preset_catalog import PRESETS, DatabasePreset, Filter, Preset
from syna.databases.properties import PropertyType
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


class ProjectTemplateViewOut(BaseModel):
    name: str
    layout: DatabaseViewLayout
    group: str | None = Field(description="Name of the field the view groups by.")
    date: str | None = Field(description="Name of the date field the view places rows by.")
    filter: ProjectTemplateFilterOut | None = Field(description="The condition rows must meet.")


class ProjectTemplateDatabaseOut(BaseModel):
    title: str
    fields: list[ProjectTemplateFieldOut]
    views: list[ProjectTemplateViewOut]
    automations: list[str] = Field(description="Created paused.")


class ProjectTemplateOut(BaseModel):
    id: ProjectTemplateId
    name: str
    description: str
    pages: list[ProjectTemplatePageOut]
    database: ProjectTemplateDatabaseOut | None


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
