"""Approved skill manifests, pinned content and browser downloads."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.claude_code.artifacts import archive
from syna.claude_code.schemas import (
    SyncedFileContent,
    SyncedSkill,
    SyncedSkillFile,
    SyncedSkillFiles,
)
from syna.errors import ApiError
from syna.permissions import Principal
from syna.skills import content, service
from syna.skills.models import Skill, SkillClient, SkillVersion, SkillVersionState


async def published_skills(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> list[SyncedSkill]:
    rows = await session.execute(
        service.visible_skills(principal, project_id=project_id)
        .where(Skill.trashed_at.is_(None))
        .order_by(Skill.id)
    )
    result = []
    for row in rows:
        found = service._found(principal, row)
        try:
            published = await service.published_version(session, found)
        except ApiError as error:
            if error.code == "skill.not_found":
                continue
            raise
        if published is None:
            continue
        version, snapshot = published
        people = await service._people(session, principal, [version.decided_by_id])
        result.append(
            SyncedSkill(
                id=found.skill.id,
                slug=snapshot.slug,
                name=snapshot.name,
                version=version.number,
                version_id=version.id,
                content_hash=version.content_hash,
                approved_at=version.decided_at,
                approved_by=people.get(version.decided_by_id) if version.decided_by_id else None,
                files=[
                    SyncedSkillFile(
                        path=path, sha256=content.sha256(text), size=content.size_of(text)
                    )
                    for path, text in content.all_files(snapshot).items()
                ],
            )
        )
    return sorted(result, key=lambda item: item.slug)


async def published_skill_files(
    session: AsyncSession, principal: Principal, skill_id: uuid.UUID, content_hash: str
) -> SyncedSkillFiles:
    found = await service.get_skill(session, principal, skill_id)
    published = await service.published_version(session, found)
    if published is None or published[0].approved_hash != content_hash:
        raise service._not_found()
    return SyncedSkillFiles(
        files=[
            SyncedFileContent(
                path=path,
                content=content.stored(text)[0],
                encoding=content.stored(text)[1],
                sha256=content.sha256(text),
            )
            for path, text in content.all_files(published[1]).items()
        ]
    )


def agent_skill_zip(slug: str, files: dict[str, str]) -> bytes:
    return archive(
        {path: content.to_bytes(text) for path, text in files.items() if path != ".syna.json"},
        directory=f"{slug}/",
    )


async def distributable_version(
    session: AsyncSession, found: service.SkillAccess, version_id: uuid.UUID
) -> SkillVersion | None:
    """Resolve an exact version while the caller holds the skill lock."""
    versions = await service._versions(session, found.skill.id)
    latest = service._candidate(found.skill, versions)
    version = next((v for v in versions if v.id == version_id), None)
    if (
        latest is None
        or version is None
        or version.state != SkillVersionState.APPROVED
        or version.suspended_at is not None
        or version.approved_by_id is None
        or version.approved_project_id != found.skill.project_id
        or version.approved_hash != version.content_hash
    ):
        return None
    intact = await service._intact(session, [latest, version])
    return version if {latest.id, version.id} <= intact else None


async def download_version(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID
) -> tuple[str, int, bytes]:
    found, _ = await service.get_version(session, principal, version_id, lock=True)
    version = await distributable_version(session, found, version_id)
    if version is None:
        raise service._version_not_found()
    snapshot = await service.version_snapshot(session, version)
    if content.content_hash(snapshot) != version.approved_hash:
        raise service._version_not_found()
    package = agent_skill_zip(snapshot.slug, content.all_files(snapshot))
    await service.upsert_usage(
        session, found, SkillClient.CLAUDE_AI, "", version.id, version.content_hash
    )
    await events.emit(
        session,
        "skill.download",
        workspace_id=found.skill.workspace_id,
        target_type="skill",
        target_id=found.skill.id,
        actor_user_id=principal.user_id,
        metadata={
            "version": version.number,
            "version_id": version.id,
            "content_hash": version.content_hash,
        },
    )
    return snapshot.slug, version.number, package
