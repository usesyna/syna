"""Browser setup, single-use downloads and scoped hook requests."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Response
from sqlalchemy import delete, func, select

from syna import events, permissions
from syna.auth import service as auth_service
from syna.auth import two_step
from syna.auth.models import PersonalAccessToken, UserSession
from syna.auth.principal import (
    PrincipalDep,
    SessionPrincipalDep,
    principal_of_session,
)
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.instance import settings as instance_settings
from syna.mcp.authorization import Authorization
from syna.messaging.models import Conversation
from syna.security import hash_token, new_token

from . import artifacts, service
from .models import ClaudeCodeBinding, ClaudeCodeInstall
from .schemas import (
    AlertChannel,
    BindingOut,
    Hook,
    HookInput,
    InstallOptions,
    InstallPreview,
    Scope,
    StartupContext,
)

router = APIRouter(prefix="/mcp/claude-code", tags=["mcp"])
_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_EXPIRY = timedelta(minutes=15)
_DOWNLOADS = Literal[
    "script",
    "zip",
    "settings.hooks.json",
    "mcp-server.json",
    "token",
    "syna-claude.py",
    "README.txt",
]
_CREDENTIAL_DOWNLOADS = {"script", "zip", "token"}


async def _ensure_enabled(session):
    if not (await instance_settings.get_settings(session)).mcp_enabled:
        raise ApiError(403, "mcp.disabled", "The MCP server is disabled")


async def _check_options(session, principal, project_id, level_rank, hooks, channel_id):
    access = await service.project_access(
        session, principal, project_id, level_rank, writes=bool(set(hooks) - {"context"})
    )
    if (
        channel_id is not None
        and await session.scalar(
            service.alert_channels(principal, project_id, level_rank).where(
                Conversation.id == channel_id
            )
        )
        is None
    ):
        raise ApiError(404, "conversation.not_found", "Conversation not found")
    return access


@router.get("/bindings")
async def list_claude_code_bindings(
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> list[BindingOut]:
    scope = permissions.access_scope_cte(principal)
    rows = await session.execute(
        select(
            ClaudeCodeBinding.token_id,
            scope.c.workspace_id,
            scope.c.project_id,
            PersonalAccessToken.max_level_rank.label("level_rank"),
            ClaudeCodeBinding.scope,
            ClaudeCodeBinding.hooks,
            ClaudeCodeBinding.channel_id,
        )
        .join(PersonalAccessToken, PersonalAccessToken.id == ClaudeCodeBinding.token_id)
        .join(
            scope,
            permissions.content_visible(
                principal,
                scope,
                PersonalAccessToken.project_ids[1],
                PersonalAccessToken.max_level_rank,
            ),
        )
        .where(PersonalAccessToken.user_id == principal.user_id)
    )
    return [BindingOut.model_validate(row._mapping) for row in rows]


@router.get("/channels", responses=responses(403, 404))
async def list_claude_code_alert_channels(
    principal: SessionPrincipalDep,
    session: SessionDep,
    project_id: uuid.UUID,
    level_rank: int,
) -> list[AlertChannel]:
    await service.project_access(session, principal, project_id, level_rank, writes=True)
    channels = await session.scalars(
        service.alert_channels(principal, project_id, level_rank).order_by(Conversation.name)
    )
    return [AlertChannel(id=channel.id, name=channel.name or "") for channel in channels]


@router.post("/install", responses=responses(403, 404))
async def prepare_claude_code_install(
    options: InstallOptions,
    principal: SessionPrincipalDep,
    session: SessionDep,
    response: Response,
) -> InstallPreview:
    """Preview the configuration or issue a 15-minute install link for it."""
    await _ensure_enabled(session)
    response.headers.update(_NO_STORE)
    authorization = Authorization()
    if options.issue_link:
        await two_step.ensure_recently_confirmed(session, principal)
        await _lock_installs(session, principal.session_id)
        if await authorization.start(session, principal) is not None:
            raise ApiError(403, "claude_code.access_changed", "Project access changed. Try again.")
        await service.check_authorization(session, principal, authorization, lock=True)
    await _check_options(
        session,
        principal,
        options.project_id,
        options.level_rank,
        options.hooks,
        options.channel_id,
    )
    if not options.issue_link:
        return InstallPreview(files=artifacts.files_for(None, options.scope, options.hooks))

    assert principal.session_id is not None
    # Replace this browser session's previous links. Other signed-in devices stay independent.
    await session.execute(
        delete(ClaudeCodeInstall).where(ClaudeCodeInstall.session_id == principal.session_id)
    )
    grant = new_token()
    expires_at = datetime.now(UTC) + _EXPIRY
    install = ClaudeCodeInstall(
        session_id=principal.session_id,
        project_id=options.project_id,
        grant_hash=hash_token(grant),
        expires_at=expires_at,
        scope=options.scope,
        level_rank=options.level_rank,
        hooks=sorted(options.hooks),
        channel_id=options.channel_id,
    )
    session.add(install)
    await session.flush()
    result = InstallPreview(
        files=artifacts.files_for(install.id, options.scope, options.hooks),
        url=artifacts.install_url(grant),
        expires_at=expires_at,
    )
    await session.commit()
    return result


async def _lock_installs(session, session_id):
    await session.execute(
        select(UserSession.id).where(UserSession.id == session_id).with_for_update(key_share=True)
    )


def _gone() -> ApiError:
    return ApiError(
        404,
        "claude_code.install_link_expired",
        "This install link has expired or was used. Generate a new link.",
        headers=_NO_STORE,
    )


@router.get("/install/{grant}", responses=responses(403, 404), response_class=Response)
async def download_claude_code_install(
    grant: Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{43}$")],
    session: SessionDep,
    file: _DOWNLOADS = "script",
) -> Response:
    """Redeem the link for a shell script, a ZIP, or individual files."""
    lookup = select(ClaudeCodeInstall).where(
        ClaudeCodeInstall.grant_hash == hash_token(grant),
        ClaudeCodeInstall.expires_at > func.clock_timestamp(),
    )
    browser_session = await session.scalar(lookup.with_only_columns(ClaudeCodeInstall.session_id))
    if browser_session is None:
        raise _gone()
    await _lock_installs(session, browser_session)
    principal = await principal_of_session(session, browser_session)
    if principal is None:
        raise _gone()

    await _ensure_enabled(session)
    authorization = Authorization()
    if await authorization.start(session, principal) is not None:
        raise _gone()
    await service.check_authorization(session, principal, authorization, lock=True)
    install = await session.scalar(lookup)
    if (
        install is None
        or file in install.downloads
        or (file in _CREDENTIAL_DOWNLOADS and _CREDENTIAL_DOWNLOADS.intersection(install.downloads))
    ):
        raise _gone()
    access = await _check_options(
        session,
        principal,
        install.project_id,
        install.level_rank,
        install.hooks,
        install.channel_id,
    )
    if install.expires_at <= datetime.now(UTC):
        raise _gone()
    hooks: set[Hook] = set(install.hooks)
    scope: Scope = install.scope
    token = None
    if file in _CREDENTIAL_DOWNLOADS:
        events.set_actor(principal.user_id, None)
        pat, token = await auth_service.create_access_token(
            session,
            principal,
            name=artifacts.CLIENT_NAME,
            workspace_id=access.workspace_id,
            read_only=not bool(hooks - {"context"}),
            expires_at=None,
            project_ids=[access.project_id],
            max_level_rank=install.level_rank,
        )
        pat.last_mcp_client = artifacts.CLIENT_NAME
        session.add(
            ClaudeCodeBinding(
                id=install.id,
                token_id=pat.id,
                scope=install.scope,
                hooks=install.hooks,
                channel_id=install.channel_id,
            )
        )
    files = artifacts.files_for(install.id, scope, hooks)
    contents = artifacts.file_contents(files, scope, hooks, token)
    name, media = file, "text/plain"
    if file == "zip":
        body, name, media = artifacts.archive(contents), "syna-claude-code.zip", "application/zip"
    elif file == "script":
        body, name, media = (
            artifacts.script(files, contents),
            "install-syna.sh",
            "text/x-shellscript",
        )
    else:
        body = contents[file]
    install.downloads = [*install.downloads, file]
    await session.commit()
    return Response(
        body,
        media_type=media,
        headers={**_NO_STORE, "Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/skill", response_class=Response)
async def download_syna_claude_skill(_: SessionPrincipalDep) -> Response:
    return Response(
        artifacts.archive({"SKILL.md": artifacts.SKILL}, directory="syna/"),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="syna-skill.zip"'},
    )


async def _hook_access(session, principal, hooks, *, writes):
    await _ensure_enabled(session)
    if principal.token_id is None or not principal.project_ids or len(principal.project_ids) != 1:
        raise ApiError(
            403, "claude_code.hook_not_enabled", "This hook is not enabled for the token"
        )
    binding = await session.scalar(
        select(ClaudeCodeBinding).where(ClaudeCodeBinding.token_id == principal.token_id)
    )
    if binding is None or not set(binding.hooks).intersection(hooks):
        raise ApiError(
            403, "claude_code.hook_not_enabled", "This hook is not enabled for the token"
        )
    authorization = Authorization()
    if await authorization.start(session, principal) is not None:
        raise ApiError(403, "claude_code.access_changed", "Project access changed. Try again.")
    if writes:
        await service.check_authorization(session, principal, authorization, lock=True)
    level = principal.max_level_rank
    assert level is not None
    access = await service.project_access(
        session, principal, next(iter(principal.project_ids)), level, writes=writes
    )
    return binding, access, level, authorization


@router.get("/hooks/context", responses=responses(403, 404))
async def claude_code_context(principal: PrincipalDep, session: SessionDep) -> StartupContext:
    _, access, _, authorization = await _hook_access(session, principal, {"context"}, writes=False)
    result = await service.startup_context(session, principal, access, authorization)
    await service.check_authorization(session, principal, authorization)
    return result


@router.post("/hooks/finish", status_code=204, responses=responses(403, 404))
async def claude_code_finish(
    report: HookInput, principal: PrincipalDep, session: SessionDep
) -> None:
    binding, access, level, authorization = await _hook_access(
        session, principal, {"save", "diary"}, writes=True
    )
    await service.finish_session(session, principal, access, level, set(binding.hooks), report)
    await service.check_authorization(session, principal, authorization)
    await session.commit()


@router.post("/hooks/tasks", status_code=204, responses=responses(403, 404))
async def claude_code_tasks(
    report: HookInput, principal: PrincipalDep, session: SessionDep
) -> None:
    binding, access, level, authorization = await _hook_access(
        session, principal, {"tasks"}, writes=True
    )
    await service.record_tasks(session, principal, access, level, report, binding.channel_id)
    await service.check_authorization(session, principal, authorization)
    await session.commit()
