"""Browser setup, single-use downloads and scoped hook requests."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, select, tuple_

from syna import events, permissions
from syna.auth import service as auth_service
from syna.auth import two_step
from syna.auth.models import PersonalAccessToken, User
from syna.auth.principal import (
    PrincipalDep,
    SessionPrincipalDep,
    principal_of_session,
    principal_of_user,
)
from syna.auth.token_locks import lock_token_owner_for_change, lock_tokens_for_change
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.instance import settings as instance_settings
from syna.mcp.authorization import Authorization
from syna.messaging.models import Conversation
from syna.security import hash_token, new_token
from syna.skills import distribution
from syna.skills import service as skill_service
from syna.skills.models import SkillClient
from syna.skills.schemas import Hash
from syna.workspaces.models import Project, WorkspaceMember

from . import artifacts, service
from .models import ClaudeCodeBinding, ClaudeCodeInstall
from .schemas import (
    AlertChannel,
    BindingOut,
    ConfirmInstallation,
    Hook,
    HookInput,
    InstallOptions,
    InstallPreview,
    Scope,
    StartupContext,
    SyncedSkill,
    SyncedSkillFiles,
    SyncedSkillUsage,
    TerminalApproval,
    TerminalExchange,
)
from .transport_client import secure_url

router = APIRouter(prefix="/mcp/claude-code", tags=["mcp"])
_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_EXPIRY = timedelta(minutes=15)
_DOWNLOADS = Literal[
    "zip",
    "settings.hooks.json",
    "mcp-server.json",
    "token",
    "syna-claude.py",
    "README.txt",
]
_CREDENTIAL_DOWNLOADS = {"terminal", "zip", "token"}
_GrantPath = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{43}$")]


def _require_secure_request(request: Request) -> None:
    # Uvicorn applies the trusted proxy's scheme, and the proxy preserves Host.
    if not secure_url(f"{request.url.scheme}://{request.url.netloc}"):
        raise ApiError(
            403, "claude_code.https_required", "Claude Code setup requires HTTPS", headers=_NO_STORE
        )


async def _ensure_enabled(session):
    if not (await instance_settings.get_settings(session)).mcp_enabled:
        raise ApiError(403, "mcp.disabled", "The MCP server is disabled")


async def _check_options(session, principal, project_id, level_rank, hooks, channel_id):
    access = await service.project_access(
        session, principal, project_id, level_rank, writes=bool(set(hooks) - {"context", "skills"})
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
        .where(
            PersonalAccessToken.user_id == principal.user_id,
            ClaudeCodeBinding.installation_id.is_not(None),
        )
    )
    return [BindingOut.model_validate(row._mapping) for row in rows]


@router.delete("/bindings/{binding_id}", status_code=204, responses=responses(404))
async def revoke_claude_code_binding(
    binding_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Revoke a personal credential identified by its local installation directory."""
    token_id = await session.scalar(
        select(PersonalAccessToken.id)
        .join(ClaudeCodeBinding, ClaudeCodeBinding.token_id == PersonalAccessToken.id)
        .where(ClaudeCodeBinding.id == binding_id, PersonalAccessToken.user_id == principal.user_id)
    )
    if token_id is None:
        raise ApiError(404, "token.not_found", "Token not found")
    await auth_service.delete_access_token(session, principal.user_id, token_id)
    await session.commit()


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
    request: Request,
    principal: SessionPrincipalDep,
    session: SessionDep,
    response: Response,
) -> InstallPreview:
    """Preview the configuration or issue a 15-minute install link for it."""
    await _ensure_enabled(session)
    response.headers.update(_NO_STORE)
    if options.issue_link:
        _require_secure_request(request)
        if await _authorize_setup(session, principal) is not None:
            raise ApiError(403, "claude_code.access_changed", "Project access changed. Try again.")
        await two_step.ensure_recently_confirmed(session, principal)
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

    artifacts.public_base()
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
        binding_id=install.id,
        url=artifacts.install_url(grant),
        expires_at=expires_at,
    )
    await session.commit()
    return result


async def _authorize_setup(session, principal):
    authorization = Authorization()
    refusal = await authorization.start(session, principal)
    if refusal is not None:
        return refusal
    return await authorization.verify(session, principal, lock="no_key_update")


def _gone() -> ApiError:
    return ApiError(
        404,
        "claude_code.install_link_expired",
        "This install link has expired or was used. Generate a new link.",
        headers=_NO_STORE,
    )


def _install_lookup(grant):
    return select(ClaudeCodeInstall).where(
        ClaudeCodeInstall.grant_hash == hash_token(grant),
        ClaudeCodeInstall.expires_at > func.clock_timestamp(),
    )


async def _load_install(session, grant, principal):
    lookup = _install_lookup(grant).where(ClaudeCodeInstall.session_id == principal.session_id)
    await _ensure_enabled(session)
    if await _authorize_setup(session, principal) is not None:
        raise _gone()
    install = await session.scalar(lookup)
    if install is None:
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
    artifacts.public_base()
    return install, access


def _credential_used(install):
    return bool(_CREDENTIAL_DOWNLOADS.intersection(install.downloads))


async def _contents(session, principal, install, access, *, credential):
    hooks: set[Hook] = set(install.hooks)
    scope: Scope = install.scope
    token = None
    if credential:
        events.set_actor(principal.user_id, None)
        pat, token = await auth_service.create_access_token(
            session,
            principal,
            name=artifacts.CLIENT_NAME,
            workspace_id=access.workspace_id,
            read_only=not bool(hooks - {"context", "skills"}),
            expires_at=datetime.now(UTC) + _EXPIRY,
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
    return files, contents


@router.get("/install/{grant}", responses=responses(403, 404), response_class=Response)
async def download_claude_code_install(
    grant: _GrantPath,
    request: Request,
    principal: SessionPrincipalDep,
    session: SessionDep,
    file: _DOWNLOADS,
) -> Response:
    """Download a ZIP or individual files with the session that issued the link."""
    _require_secure_request(request)
    install, access = await _load_install(session, grant, principal)
    if (
        file in install.downloads
        or "terminal" in install.downloads
        or (file in _CREDENTIAL_DOWNLOADS and _credential_used(install))
    ):
        raise _gone()
    _, contents = await _contents(
        session, principal, install, access, credential=file in _CREDENTIAL_DOWNLOADS
    )
    name, media = file, "text/plain"
    if file == "zip":
        body, name, media = artifacts.archive(contents), "syna-claude-code.zip", "application/zip"
    else:
        body = contents[file]
    install.downloads = [*install.downloads, file]
    await session.commit()
    return Response(
        body,
        media_type=media,
        headers={**_NO_STORE, "Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/install/{grant}/bootstrap", responses=responses(403, 404), response_class=Response)
async def bootstrap_claude_code_install(
    grant: _GrantPath, request: Request, session: SessionDep
) -> Response:
    """Serve the terminal bootstrap without a credential or any project content."""
    _require_secure_request(request)
    await _ensure_enabled(session)
    install = await session.scalar(_install_lookup(grant))
    if install is None or _credential_used(install):
        raise _gone()
    return Response(
        artifacts.script(grant, install.scope, set(install.hooks)),
        media_type="text/x-shellscript",
        headers=_NO_STORE,
    )


@router.post("/install/{grant}/approve", status_code=204, responses=responses(403, 404))
async def approve_claude_code_install(
    grant: _GrantPath,
    request: Request,
    approval: TerminalApproval,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> Response:
    """Approve the verifier presented by one terminal, using the issuing browser session."""
    _require_secure_request(request)
    install, _ = await _load_install(session, grant, principal)
    await two_step.ensure_recently_confirmed(session, principal)
    if _credential_used(install) or install.terminal_challenge not in (None, approval.challenge):
        raise _gone()
    install.terminal_challenge = approval.challenge
    await session.commit()
    return Response(status_code=204, headers=_NO_STORE)


@router.post(
    "/install/{grant}/exchange",
    responses={**responses(403, 404), 202: {"description": "Waiting for browser approval"}},
)
async def exchange_claude_code_install(
    grant: _GrantPath, request: Request, exchange: TerminalExchange, session: SessionDep
) -> Response:
    """Consume browser approval and issue the matching terminal one credential."""
    _require_secure_request(request)
    lookup = _install_lookup(grant)
    row = (
        await session.execute(
            lookup.with_only_columns(
                ClaudeCodeInstall.session_id,
                ClaudeCodeInstall.terminal_challenge,
                ClaudeCodeInstall.downloads,
            )
        )
    ).one_or_none()
    if row is None or _credential_used(row):
        raise _gone()
    if row.terminal_challenge is None:
        return Response(status_code=202, headers=_NO_STORE)
    challenge = hash_token(exchange.verifier)
    if row.terminal_challenge != challenge:
        raise _gone()
    principal = await principal_of_session(session, row.session_id)
    if principal is None:
        raise _gone()
    install, access = await _load_install(session, grant, principal)
    if _credential_used(install) or install.terminal_challenge != challenge:
        raise _gone()
    files, contents = await _contents(session, principal, install, access, credential=True)
    install.downloads = [*install.downloads, "terminal"]
    await session.commit()
    return JSONResponse(
        {"entries": [(file.kind, file.destination, contents[file.name]) for file in files]},
        headers=_NO_STORE,
    )


async def _lock_install_credential(
    confirmation: ConfirmInstallation, request: Request, session: SessionDep
) -> tuple[PersonalAccessToken, ClaudeCodeBinding]:
    _require_secure_request(request)
    await _ensure_enabled(session)
    lookup = select(PersonalAccessToken).where(
        PersonalAccessToken.token_hash == hash_token(confirmation.token)
    )
    # Serialize installers for the owner. Membership changes can revoke tokens,
    # so take the membership lock before locking any credentials.
    scope = (
        await session.execute(
            lookup.with_only_columns(
                User.id, PersonalAccessToken.workspace_id, PersonalAccessToken.project_ids[1]
            )
            .join(User, User.id == PersonalAccessToken.user_id)
            .where(User.is_active)
        )
    ).one_or_none()
    if scope is None:
        raise _gone()
    owner_id, workspace_id, project_id = scope
    await lock_token_owner_for_change(session, owner_id)
    if (
        await session.scalar(
            select(User.id)
            .where(User.id == owner_id, User.is_active)
            .with_for_update(key_share=True)
        )
        is None
    ):
        raise _gone()
    # A project visibility change needs no membership locks.
    await session.execute(
        select(Project.id).where(Project.id == project_id).with_for_update(read=True)
    )
    # Project membership changes take this workspace membership lock too.
    await session.execute(
        select(WorkspaceMember.id)
        .where(WorkspaceMember.user_id == owner_id, WorkspaceMember.workspace_id == workspace_id)
        .with_for_update(read=True)
    )
    pat = (
        await lock_tokens_for_change(
            session,
            lookup.join(ClaudeCodeBinding, ClaudeCodeBinding.token_id == PersonalAccessToken.id),
        )
    ).one_or_none()
    if pat is None:
        raise _gone()
    binding = await session.scalar(
        select(ClaudeCodeBinding).where(ClaudeCodeBinding.token_id == pat.id)
    )
    if binding is None:
        raise _gone()
    if project_id is None or pat.project_ids != [project_id] or pat.max_level_rank is None:
        raise _gone()
    if pat.expires_at is not None and pat.expires_at <= datetime.now(UTC):
        raise _gone()
    principal = replace(
        await principal_of_user(session, owner_id),
        workspace_id=workspace_id,
        project_ids=frozenset({project_id}),
        read_only=pat.read_only,
    )
    await service.project_access(
        session,
        principal,
        project_id,
        pat.max_level_rank,
        writes=bool(set(binding.hooks) - {"context", "skills"}),
    )
    if binding.installation_id not in (None, confirmation.installation_id):
        raise ApiError(
            409,
            "claude_code.install_already_confirmed",
            "This installation was already confirmed in another checkout. Download a fresh bundle.",
            headers=_NO_STORE,
        )
    return pat, binding


def _checkout_credentials(pat, binding, installation_id):
    return (
        select(PersonalAccessToken.id)
        .join(ClaudeCodeBinding, ClaudeCodeBinding.token_id == PersonalAccessToken.id)
        .where(
            PersonalAccessToken.user_id == pat.user_id,
            ClaudeCodeBinding.installation_id == installation_id,
            ClaudeCodeBinding.scope == binding.scope,
        )
    )


@router.post("/install/confirm", status_code=204, responses=responses(403, 404, 409))
async def confirm_claude_code_install(
    confirmation: ConfirmInstallation, request: Request, session: SessionDep
) -> Response:
    """Activate the new credential so the installer can publish its files."""
    pat, binding = await _lock_install_credential(confirmation, request, session)
    if binding.installation_id is not None:
        return Response(status_code=204, headers=_NO_STORE)
    newer = _checkout_credentials(pat, binding, confirmation.installation_id).where(
        tuple_(PersonalAccessToken.created_at, PersonalAccessToken.id) > (pat.created_at, pat.id)
    )
    if pat.expires_at is None or await session.scalar(newer.limit(1)) is not None:
        raise _gone()
    events.set_actor(pat.user_id, None)
    binding.installation_id = confirmation.installation_id
    await events.emit(
        session,
        "token.activate",
        workspace_id=pat.workspace_id,
        target_type="token",
        target_id=pat.id,
    )
    await session.commit()
    return Response(status_code=204, headers=_NO_STORE)


@router.post("/install/finalize", status_code=204, responses=responses(403, 404, 409))
async def finalize_claude_code_install(
    confirmation: ConfirmInstallation, request: Request, session: SessionDep
) -> Response:
    """After publication, make the credential permanent and retire older credentials."""
    pat, binding = await _lock_install_credential(confirmation, request, session)
    if binding.installation_id is None:
        raise _gone()
    older = _checkout_credentials(pat, binding, binding.installation_id).where(
        tuple_(PersonalAccessToken.created_at, PersonalAccessToken.id) < (pat.created_at, pat.id)
    )
    events.set_actor(pat.user_id, None)
    token_ids = await lock_tokens_for_change(session, older.order_by(PersonalAccessToken.id))
    if pat.expires_at is not None:
        if pat.expires_at <= datetime.now(UTC):
            raise _gone()
        pat.expires_at = None
        await events.emit(
            session,
            "token.finalize",
            workspace_id=pat.workspace_id,
            target_type="token",
            target_id=pat.id,
        )
    for token_id in token_ids:
        await auth_service.delete_access_token(session, pat.user_id, token_id)
    await session.commit()
    return Response(status_code=204, headers=_NO_STORE)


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


@router.post("/hooks/finish", status_code=204, responses=responses(403, 404, 503))
async def claude_code_finish(
    report: HookInput, principal: PrincipalDep, session: SessionDep
) -> None:
    binding, access, level, authorization = await _hook_access(
        session, principal, {"save", "diary"}, writes=True
    )
    await service.finish_session(session, principal, access, level, set(binding.hooks), report)
    await service.check_authorization(session, principal, authorization)
    await session.commit()


@router.post("/hooks/tasks", status_code=204, responses=responses(403, 404, 503))
async def claude_code_tasks(
    report: HookInput, principal: PrincipalDep, session: SessionDep
) -> None:
    binding, access, level, authorization = await _hook_access(
        session, principal, {"tasks"}, writes=True
    )
    await service.record_tasks(session, principal, access, level, report, binding.channel_id)
    await service.check_authorization(session, principal, authorization)
    await session.commit()


@router.get("/hooks/skills", responses=responses(403, 404))
async def claude_code_skills(principal: PrincipalDep, session: SessionDep) -> list[SyncedSkill]:
    _, access, _, authorization = await _hook_access(session, principal, {"skills"}, writes=False)
    result = await distribution.published_skills(session, principal, access.project_id)
    await service.check_authorization(session, principal, authorization)
    return result


@router.get("/hooks/skills/{skill_id}/files", responses=responses(403, 404))
async def claude_code_skill_files(
    skill_id: uuid.UUID, content_hash: Hash, principal: PrincipalDep, session: SessionDep
) -> SyncedSkillFiles:
    _, _, _, authorization = await _hook_access(session, principal, {"skills"}, writes=False)
    result = await distribution.published_skill_files(session, principal, skill_id, content_hash)
    await service.check_authorization(session, principal, authorization)
    return result


@router.post("/hooks/skills/usage", status_code=204, responses=responses(403, 404, 503))
async def report_synced_skills(
    report: SyncedSkillUsage, principal: PrincipalDep, session: SessionDep
) -> None:
    binding, _, _, authorization = await _hook_access(session, principal, {"skills"}, writes=False)
    await service.check_authorization(session, principal, authorization, lock=True)
    for entry in sorted(report.skills, key=lambda skill: skill.skill_id):
        try:
            found = await skill_service.get_skill(session, principal, entry.skill_id, lock=True)
            version = await distribution.distributable_version(session, found, entry.version_id)
            if version is None or version.approved_hash != entry.content_hash:
                continue
            await skill_service.upsert_usage(
                session,
                found,
                client=SkillClient.CLAUDE_CODE,
                installation_id=str(binding.installation_id or ""),
                version_id=version.id,
                content_hash=entry.content_hash,
            )
        except ApiError as error:
            if error.code != "skill.not_found":
                raise
    await service.check_authorization(session, principal, authorization)
    await session.commit()
