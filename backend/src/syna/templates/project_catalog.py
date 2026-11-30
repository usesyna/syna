"""Built-in project templates assembled from page templates and database presets."""

from dataclasses import dataclass

from pydantic import BaseModel, Field

from syna.databases.preset_catalog import PRESETS, DatabasePreset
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


class ProjectTemplateDatabaseOut(BaseModel):
    title: str
    views: list[str]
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


def catalog(language: Language) -> list[ProjectTemplateOut]:
    lang = int(language == "it")
    result = []
    for key, template in PROJECT_TEMPLATES.items():
        preset = PRESETS[template.database] if template.database else None
        result.append(
            ProjectTemplateOut(
                id=key,
                name=template.name[lang],
                description=template.description[lang],
                pages=[
                    ProjectTemplatePageOut(id=page, title=BUILT_INS[page][language][0])
                    for page in template.pages
                ],
                database=ProjectTemplateDatabaseOut(
                    title=preset.name[lang],
                    views=[view.name[lang] for view in preset.views],
                    automations=[suggestion.name[lang] for suggestion in preset.suggestions],
                )
                if preset
                else None,
            )
        )
    return result
