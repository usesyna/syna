"""Write-only database forms and the exact projection confirmed for a public link."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from pydantic import HttpUrl, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.auth.models import User, UserKind
from syna.auth.principal import principal_of_user
from syna.config import get_settings
from syna.crypto import decrypt, encrypt
from syna.databases import rows, status_rules, views
from syna.databases.access import DatabaseAccess, load_database
from syna.databases.form_schemas import (
    FormChoice,
    FormCondition,
    FormContent,
    FormEditorState,
    FormField,
    FormFieldSettings,
    FormPreview,
    FormPublish,
    FormReceipt,
    FormSettings,
    InternalFormReceipt,
)
from syna.databases.models import DatabaseForm, DatabaseView, DatabaseViewLayout
from syna.databases.properties import (
    MAX_URL_LENGTH,
    OPTION_TYPES,
    Property,
    PropertyType,
    Schema,
    clean_value,
    is_empty,
)
from syna.db import matches_ids
from syna.errors import ApiError
from syna.notifications import registry
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal
from syna.security import hash_token, new_token
from syna.sharing import service as sharing
from syna.workspaces import people as known_people
from syna.workspaces.models import Role, WorkspaceMember

T = PropertyType
PUBLIC_TYPES = frozenset(
    {
        T.TITLE,
        T.TEXT,
        T.NUMBER,
        T.DATE,
        T.SELECT,
        T.MULTI_SELECT,
        T.STATUS,
        T.CHECKBOX,
        T.URL,
        T.EMAIL,
    }
)
SUPPORTED_TYPES = PUBLIC_TYPES | {T.PERSON}
# Fields whose answer can show another one.
CONDITION_TYPES = OPTION_TYPES | {T.CHECKBOX}


def gone() -> ApiError:
    return ApiError(404, "database_form.not_found", "This form is no longer available")


def invalid() -> ApiError:
    return ApiError(422, "database_form.invalid", "Check the form fields and their values")


def checked_url(value: str) -> str:
    if any(ord(char) <= 32 or char == "\\" for char in value):
        raise invalid()
    try:
        url = HttpUrl(value)
    except ValidationError:
        raise invalid() from None
    normalized = str(url)
    if url.username is not None or url.password is not None or len(normalized) > MAX_URL_LENGTH:
        raise invalid()
    return normalized


def _clean(prop: Property, value: Any) -> Any:
    try:
        value = clean_value(prop, value)
        if value and prop.type is T.URL:
            value = checked_url(value)
        return value
    except (ApiError, OverflowError, ValueError):
        # Normal property errors can include names and submitted values.
        raise invalid() from None


async def _people(
    session: AsyncSession, workspace_id: uuid.UUID, *readers: Principal | None
) -> list[FormChoice]:
    """Who a form offers: only people that who made it and who fills it in may both know of."""
    limits = [await known_people.seen(session, one, workspace_id) for one in readers if one]
    members = permissions.workspace_members_with_access(workspace_id).subquery()
    people = await session.execute(
        select(User.id, User.name)
        .join(members, members.c.user_id == User.id)
        .where(*(known_people.among(User.id, known) for known in limits))
        .order_by(User.name, User.id)
    )
    return [FormChoice(id=str(person.id), name=person.name) for person in people]


def _condition(field: FormFieldSettings, properties: dict[str, Property]) -> FormCondition | None:
    """What shows the field: a visible field before it, with the answers it still offers."""
    if field.show_when is None:
        return None
    source = properties.get(field.show_when.property_id)
    if source is None or source.type not in CONDITION_TYPES:
        raise invalid()
    offered = (
        {"true", "false"}
        if source.type is T.CHECKBOX
        else {option["id"] for option in source.options}
    )
    values = [value for value in dict.fromkeys(field.show_when.values) if value in offered]
    if not values:
        raise invalid()
    return FormCondition(property_id=source.id, values=values)


def _is_shown(field: FormField, answers: dict[str, Any]) -> bool:
    """Whether the answers given so far show the field; one that is not shown has no answer."""
    if field.show_when is None:
        return True
    answer = answers.get(field.show_when.property_id)
    if isinstance(answer, bool):
        answer = "true" if answer else "false"
    given = answer if isinstance(answer, list) else [answer]
    return any(value in field.show_when.values for value in given)


@dataclass(slots=True)
class Projection:
    content: FormContent
    hidden: dict[str, Any]
    properties: dict[str, Property]


def _project(
    title: str,
    settings: FormSettings,
    schema: Schema,
    *,
    people: list[FormChoice] | None = None,
) -> Projection:
    public = people is None
    fields, hidden, properties = [], {}, {}
    for field in settings.fields:
        if public and field.property_type is T.PERSON and not field.hidden:
            continue
        prop = schema.get(field.property_id)
        if (
            prop is None
            or prop.type != field.property_type
            or prop.type not in SUPPORTED_TYPES
            or prop.id in properties
            or prop.id in hidden
        ):
            raise invalid()
        if field.hidden:
            if is_empty(value := _clean(prop, field.default)):
                raise invalid()
            hidden[prop.id] = value
            continue
        options = [option for option in prop.options if option["id"] in field.option_ids]
        if prop.type in OPTION_TYPES and not options:
            raise invalid()
        choices = (
            people or []
            if prop.type is T.PERSON
            else [FormChoice(id=option["id"], name=option["name"]) for option in options]
        )
        safe = Property(prop.id, field.label.strip() or prop.name, prop.type, {"options": options})
        default = _clean(safe, field.default)
        if prop.type is T.PERSON and set(default) - {choice.id for choice in choices}:
            raise invalid()
        show_when = _condition(field, properties)
        properties[prop.id] = safe
        fields.append(
            FormField(
                id=prop.id,
                type=prop.type,
                label=safe.name,
                help_text=field.help_text,
                required=field.required,
                default=default,
                choices=choices,
                show_when=show_when,
            )
        )
    return Projection(
        FormContent(title=title, description=settings.description, fields=fields),
        hidden,
        properties,
    )


def _preview(view: DatabaseView, page: Page, settings: FormSettings, schema: Schema) -> FormPreview:
    projection = _project(view.name, settings, schema)
    if not projection.content.fields:
        raise invalid()
    content = projection.content.model_dump(mode="json")
    for field in content["fields"]:
        # Left out when unused: forms confirmed before conditions existed stay confirmed.
        if field["show_when"] is None:
            del field["show_when"]
    # Bind confirmation to the actual audience projection and to the destination.
    payload = {
        "form": content,
        "hidden": projection.hidden,
        "confirmation": settings.confirmation,
        "redirect_url": settings.redirect_url,
        "project": str(page.project_id),
        "level": page.level_rank,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return FormPreview(form=projection.content, digest=digest, level_rank=page.level_rank)


async def _manager(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID, *, write: bool = False
) -> tuple[DatabaseView, DatabaseForm | None]:
    permissions.ensure_role(found.access, Role.EDITOR)
    if write:
        if not await permissions.lock_active_tenancy(
            session, found.page.workspace_id, found.page.project_id, write_project=True
        ):
            raise gone()
        fresh = await _editor(session, found.page, found.principal)
        if fresh is None:
            raise gone()
        found = fresh
        await load_database(session, found.id, for_update=True)
    return await _configuration(session, found, view_id, lock=write)


async def _configuration(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID, *, lock: bool = False
) -> tuple[DatabaseView, DatabaseForm | None]:
    view = await views.get_view(session, found, view_id, for_update=lock)
    if view.layout is not DatabaseViewLayout.FORM:
        raise gone()
    return view, await session.get(DatabaseForm, view.id, populate_existing=True)


def _settings(form: DatabaseForm | None) -> FormSettings:
    if form is None:
        return FormSettings()
    settings = form.settings
    redirect = settings.get("redirect_url")
    # Older saves could store a redirect that grew past the limit during normalization.
    if isinstance(redirect, str) and len(redirect) > MAX_URL_LENGTH:
        settings = {**settings, "redirect_url": None}
    return FormSettings.model_validate(settings)


async def read_settings(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID
) -> FormSettings:
    _, form = await _configuration(session, found, view_id)
    return _settings(form)


async def editor_state(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID
) -> FormEditorState:
    view, form = await _manager(session, found, view_id)
    settings = _settings(form)
    active = False
    url = None
    if form is not None and form.token_encrypted:
        token = decrypt(form.token_encrypted)
        url = f"{get_settings().public_base_url.rstrip('/')}/share/form/{token}"
        active = await _public_editor(session, view, found.page, form, settings) is not None
    return FormEditorState(
        settings=settings,
        public_url=url,
        public_active=active,
        needs_attention=form is not None and form.needs_attention,
    )


async def _record(
    session: AsyncSession, action: str, page: Page, view_id: uuid.UUID, **metadata: Any
) -> None:
    await events.emit(
        session,
        f"database_form.{action}",
        workspace_id=page.workspace_id,
        target_type="database_form",
        target_id=view_id,
        metadata={"database_id": page.id, **metadata},
    )


async def save(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID, settings: FormSettings
) -> FormEditorState:
    await change_settings(session, found, view_id, settings)
    await session.commit()
    return await editor_state(session, found, view_id)


async def change_settings(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID, settings: FormSettings
) -> None:
    """Replace the settings; whether the form takes answers stays as it is. A public link
    whose form changes waits for a person to confirm it again."""
    view, form = await _manager(session, found, view_id, write=True)
    database = await load_database(session, found.id)
    settings.enabled = _settings(form).enabled
    # Reject content PostgreSQL cannot store in JSONB.
    if "\\u0000" in json.dumps(settings.model_dump(mode="json")):
        raise invalid()
    if settings.redirect_url:
        settings.redirect_url = checked_url(settings.redirect_url.strip())
    people = await _people(session, found.page.workspace_id, found.principal)
    schema = Schema(database.properties)
    inputs = _project(view.name, settings, schema, people=people)
    people_ids = {person.id for person in people}
    if any(
        set(inputs.hidden[field.property_id]) - people_ids
        for field in settings.fields
        if field.hidden and field.property_type is T.PERSON
    ):
        raise invalid()
    await rows.check_references(
        session,
        found.principal,
        found.page.workspace_id,
        schema,
        inputs.hidden,
        project_id=found.page.project_id,
    )
    if settings.enabled and not inputs.content.fields:
        raise invalid()
    if set(map(str, settings.notify_user_ids)) - people_ids:
        raise invalid()
    if form is None:
        form = DatabaseForm(id=view.id)
        session.add(form)
    form.editor_id = found.principal.user_id
    form.project_id = found.page.project_id
    form.level_rank = found.page.level_rank
    if form.confirmed_digest:
        try:
            current = _preview(view, found.page, settings, Schema(database.properties))
            if not settings.enabled or current.digest != form.confirmed_digest:
                form.confirmed_digest = None
        except ApiError:
            form.confirmed_digest = None
    form.settings = settings.model_dump(mode="json")
    form.needs_attention = False
    await _record(session, "update", found.page, view.id)


async def set_accepting(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID, enabled: bool
) -> FormEditorState:
    view, form = await _manager(session, found, view_id, write=True)
    if form is None:
        raise gone()
    if enabled:
        database = await load_database(session, found.id)
        people = await _people(session, found.page.workspace_id, found.principal)
        projection = _project(
            view.name, _settings(form), Schema(database.properties), people=people
        )
        if not projection.content.fields:
            raise invalid()
        form.editor_id = found.principal.user_id
        form.project_id = found.page.project_id
        form.level_rank = found.page.level_rank
    if enabled != _settings(form).enabled:
        form.settings = {**form.settings, "enabled": enabled}
        form.confirmed_digest = None
        await _record(session, "open" if enabled else "close", found.page, view.id)
    await session.commit()
    return await editor_state(session, found, view_id)


async def preview(session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID) -> FormPreview:
    view, form = await _manager(session, found, view_id)
    await sharing.ensure_can_publish(session, found.page_access)
    settings = _settings(form)
    if not settings.enabled:
        raise gone()
    return _preview(view, found.page, settings, Schema(found.database.properties))


async def publish(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID, change: FormPublish
) -> FormEditorState:
    view, form = await _manager(session, found, view_id, write=True)
    await sharing.ensure_can_publish(session, found.page_access)
    settings = _settings(form)
    if form is None or not settings.enabled:
        raise gone()
    if not change.confirm:
        raise ApiError(422, "database_form.confirm_required", "Confirm the public audience")
    database = await load_database(session, found.id)
    current = _preview(view, found.page, settings, Schema(database.properties))
    if current.digest != change.digest:
        raise ApiError(409, "database_form.preview_stale", "Review the current public preview")
    if not form.token_hash:
        token = new_token()
        form.token_hash = hash_token(token)
        form.token_encrypted = encrypt(token)
    form.confirmed_digest = current.digest
    form.confirmed_by_id = found.principal.user_id
    await _record(session, "publish", found.page, view.id)
    await session.commit()
    return await editor_state(session, found, view_id)


async def revoke(session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID) -> None:
    view, form = await _manager(session, found, view_id, write=True)
    if form is not None and form.token_hash is not None:
        form.token_hash = form.token_encrypted = form.confirmed_digest = None
        form.confirmed_by_id = None
        await _record(session, "revoke", found.page, view.id)
    await session.commit()


async def _editor(session: AsyncSession, page: Page, principal: Principal) -> DatabaseAccess | None:
    project_id = page.project_id
    found = await pages.find_page(session, principal, page.id)
    if (
        found is None
        or found.page.project_id != project_id
        or found.page.trashed_at is not None
        or not found.access.role.at_least(Role.EDITOR)
    ):
        return None
    return DatabaseAccess(
        found.page, found.access, await load_database(session, page.id), principal
    )


async def _authorizing_editor(
    session: AsyncSession, page: Page, user_id: uuid.UUID | None
) -> DatabaseAccess | None:
    if user_id is None:
        return None
    if await session.scalar(select(User.kind).where(User.id == user_id)) is not UserKind.PERSON:
        return None
    principal = await principal_of_user(session, user_id, include_active_sessions=True)
    return await _editor(session, page, principal)


async def _public_editor(
    session: AsyncSession,
    view: DatabaseView,
    page: Page,
    form: DatabaseForm,
    settings: FormSettings,
) -> DatabaseAccess | None:
    if not settings.enabled or not form.confirmed_digest:
        return None
    try:
        editor = await _authorizing_editor(session, page, form.confirmed_by_id)
        if editor is None:
            return None
        if (
            _preview(view, editor.page, settings, Schema(editor.database.properties)).digest
            != form.confirmed_digest
        ):
            return None
        await sharing.ensure_can_publish(session, editor.page_access, kept=True)
        return editor
    except (ApiError, HTTPException):
        return None


@dataclass(slots=True)
class OpenForm:
    view_id: uuid.UUID
    settings: FormSettings
    editor: DatabaseAccess
    projection: Projection


async def open_form(
    session: AsyncSession,
    *,
    view_id: uuid.UUID | None = None,
    token: str | None = None,
    principal: Principal | None = None,
) -> OpenForm:
    public = token is not None
    locator = DatabaseForm.token_hash == hash_token(token) if public else DatabaseForm.id == view_id
    stmt = (
        select(DatabaseView, Page, DatabaseForm)
        .join(DatabaseForm, DatabaseForm.id == DatabaseView.id)
        .join(Page, Page.id == DatabaseView.database_id)
        .where(
            locator,
            DatabaseView.layout == DatabaseViewLayout.FORM,
            DatabaseView.deleted_at.is_(None),
            Page.kind == PageKind.DATABASE,
            Page.trashed_at.is_(None),
            Page.audience_id.is_(None),
            permissions.active_tenancy(Page.workspace_id, Page.project_id),
        )
        .execution_options(populate_existing=True)
    )
    entry = (await session.execute(stmt)).one_or_none()
    if entry is None or (not public and principal is None):
        raise gone()
    view, page, form = entry
    settings = _settings(form)
    if not settings.enabled:
        raise gone()
    people = None
    if public:
        editor = await _public_editor(session, view, page, form, settings)
    else:
        assert principal is not None
        access = await permissions.get_project_access(session, principal, page.project_id)
        if (
            not settings.allow_internal
            or access is None
            or not access.role.at_least(Role.VIEWER)
            or form.project_id != page.project_id
            or form.level_rank != page.level_rank
        ):
            raise gone()
        editor = await _authorizing_editor(session, page, form.editor_id)
        if editor is not None and any(
            field.property_type is T.PERSON and not field.hidden for field in settings.fields
        ):
            people = await _people(session, page.workspace_id, editor.principal, principal)
        else:
            people = []
    if editor is None:
        raise gone()
    try:
        projection = _project(
            view.name, settings, Schema(editor.database.properties), people=people
        )
    except ApiError:
        raise gone() from None
    if not projection.content.fields:
        raise gone()
    return OpenForm(view.id, settings, editor, projection)


async def lock_submission(
    session: AsyncSession,
    opened: OpenForm,
    *,
    token: str | None = None,
    principal: Principal | None = None,
) -> OpenForm:
    """Lock an authorized submission and recheck it against current access and schema."""
    page = opened.editor.page
    project_id = page.project_id
    if not await permissions.lock_active_tenancy(
        session, page.workspace_id, project_id, write_project=True
    ):
        raise gone()
    if await session.scalar(select(Page.project_id).where(Page.id == page.id)) != project_id:
        raise gone()
    # Row creation also locks paired database schemas in this order.
    await rows.lock_with_partners(session, page.id, exclusive=True)
    return await open_form(session, view_id=opened.view_id, token=token, principal=principal)


async def _mover(
    session: AsyncSession,
    editor: DatabaseAccess,
    answers: dict[str, Any],
    submitter: Principal | None,
) -> status_rules.Mover | None:
    """Who the rules of a status judge: who answers, for a status the form asks for. One the
    form fixes is of who made it (None)."""
    asked = status_rules.ruled(Schema(editor.database.properties))
    if not any(prop.id in answers for prop in asked):
        return None
    if submitter is None:
        return status_rules.Mover(None)
    access = await permissions.get_project_access(session, submitter, editor.page.project_id)
    if access is None:
        return status_rules.Mover(None)
    return await status_rules.mover_of(session, submitter, access)


async def submit(
    session: AsyncSession,
    opened: OpenForm,
    values: dict[str, Any],
    *,
    submitter: Principal | None = None,
) -> FormReceipt:
    projection = opened.projection
    if values.keys() - projection.properties.keys():
        raise invalid()
    visible: dict[str, Any] = {}
    answers: dict[str, Any] = {}
    for field in projection.content.fields:
        if not _is_shown(field, answers):
            # Never asked: what was typed before it went away is not kept.
            continue
        value = _clean(projection.properties[field.id], values.get(field.id, field.default))
        if field.required and (
            is_empty(value) or value is False or (isinstance(value, str) and not value.strip())
        ):
            raise ApiError(
                422,
                "database_form.required",
                "Complete the required field",
                params={"field": field.label},
            )
        if field.type is T.PERSON and set(value) - {choice.id for choice in field.choices}:
            raise invalid()
        answers[field.id] = value
        # The internal receipt describes the respondent's input only.
        if field.id in values:
            visible[field.id] = value
    editor = opened.editor
    raw = {
        **projection.hidden,
        **{
            field.id: visible.get(field.id, field.default)
            for field in projection.content.fields
            if field.id in answers
        },
    }
    if submitter is None:
        fixed_people = {
            field.property_id: {uuid.UUID(value) for value in projection.hidden[field.property_id]}
            for field in opened.settings.fields
            if field.hidden and field.property_type is T.PERSON
        }
        if fixed_people:
            user_ids = set().union(*fixed_people.values())
            # Keep membership removal ordered with the reference check in create_row.
            members = permissions.workspace_members_with_access(editor.page.workspace_id)
            active = set(
                await session.scalars(
                    members.with_only_columns(WorkspaceMember.user_id)
                    .where(WorkspaceMember.user_id.in_(user_ids))
                    # Member removal locks rows in id order: the same order cannot deadlock.
                    .order_by(WorkspaceMember.id)
                    .with_for_update(read=True, of=WorkspaceMember)
                )
            )
            stale_fields = [key for key, assignees in fixed_people.items() if assignees - active]
            for key in stale_fields:
                raw.pop(key)
            if stale_fields:
                marked = await session.scalar(
                    update(DatabaseForm)
                    .where(
                        DatabaseForm.id == opened.view_id, DatabaseForm.needs_attention.is_(False)
                    )
                    .values(needs_attention=True)
                    .returning(DatabaseForm.id)
                )
                if marked is not None:
                    await _record(session, "mark_needs_attention", editor.page, opened.view_id)
    try:
        row_id = await rows.create_row(
            session,
            editor.principal,
            editor,
            values=raw,
            author_id=submitter.user_id if submitter else None,
            public_form_submission=submitter is None,
            apply_status_defaults=False,
            mover=await _mover(session, editor, answers, submitter),
        )
    except ApiError as error:
        if error.code == "database.invalid":
            raise invalid() from None
        if error.code in status_rules.REFUSALS:
            # Who fills the form in may not see the database: only the field of theirs is named.
            asked = projection.properties.get(error.params["property_id"])
            raise ApiError(
                422,
                "database_form.status_not_allowed",
                "A new row cannot start with this status",
                params={"field": asked.name if asked is not None else None},
            ) from None
        raise
    if opened.settings.notify_user_ids:
        notices = await registry.create(
            session,
            registry.Notice(
                kind="database_form_submission",
                workspace_id=editor.page.workspace_id,
                user_ids=opened.settings.notify_user_ids,
                source=registry.Ref("page", row_id),
                target=registry.Ref("database_form_submission", row_id),
                actor_id=submitter.user_id if submitter else None,
            ),
        )
        await registry.publish(session, notices)
    await _record(
        session, "submit", editor.page, opened.view_id, public=submitter is None, row_id=row_id
    )
    await session.commit()
    receipt = FormReceipt(
        confirmation=opened.settings.confirmation,
        redirect_url=opened.settings.redirect_url,
    )
    if submitter is not None:
        return InternalFormReceipt(**receipt.model_dump(), values=visible)
    return receipt


async def _on_workspace_settings(session: AsyncSession, event: events.Event) -> None:
    if stopped := event.payload["stopped"].get("form"):
        await session.execute(
            update(DatabaseForm).where(DatabaseForm.id.in_(stopped)).values(confirmed_digest=None)
        )


async def _on_page_change(session: AsyncSession, event: events.Event) -> None:
    if event.action == "page.move":
        if event.metadata["from"]["project_id"] == event.metadata["to"]["project_id"]:
            return
        affected = event.metadata["page_ids"]
    else:
        affected = event.payload["page_ids"]
    if not affected:
        return
    form_ids = select(DatabaseView.id).where(
        matches_ids(DatabaseView.database_id, [uuid.UUID(str(page_id)) for page_id in affected])
    )
    await session.execute(
        update(DatabaseForm)
        .where(DatabaseForm.id.in_(form_ids), DatabaseForm.confirmed_digest.is_not(None))
        .values(confirmed_digest=None, confirmed_by_id=None)
    )


events.subscribe(_on_workspace_settings, actions=["workspace.change_settings"])
events.subscribe(_on_page_change, actions=["page.move", "page.change_level", "page.trash"])
