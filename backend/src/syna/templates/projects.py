"""Fill a new project with the parts of a built-in or saved project template."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import presets
from syna.errors import ApiError
from syna.permissions import Principal, ProjectAccess
from syna.templates import saved, service
from syna.templates.project_catalog import (
    AUTOMATIONS,
    DATABASE,
    PROJECT_TEMPLATES,
    optional_parts,
)
from syna.workspaces.schemas import UseProjectTemplate


async def apply_project_template(
    session: AsyncSession, principal: Principal, access: ProjectAccess, args: UseProjectTemplate
) -> None:
    skip = set(args.skip)
    if isinstance(args.id, uuid.UUID):
        await saved.apply_saved_template(session, principal, access, args.id, skip=skip)
        return
    template = PROJECT_TEMPLATES[args.id]
    if unknown := skip - optional_parts(template):
        raise ApiError(
            422,
            "project_template.part",
            "These parts are not optional in this template",
            params={"parts": sorted(unknown)},
        )
    for page in template.pages:
        if page not in skip:
            await service.create_from_page_template(
                session,
                principal,
                access,
                service.CreateFromPageTemplate(template_id=page, language=args.language),
            )
    if template.database and DATABASE not in skip:
        await presets.create_from_database_preset(
            session,
            principal,
            access,
            presets.CreateFromDatabasePreset(preset=template.database, language=args.language),
            automations=AUTOMATIONS not in skip,
        )
