"""Settings and the small, explicit hook payloads accepted from Claude Code."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from syna.skills.schemas import Hash

Hook = Literal["context", "skills", "save", "diary", "tasks"]
Scope = Literal["repository", "global"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Grant = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]


class InstallOptions(BaseModel):
    project_id: uuid.UUID
    level_rank: int = Field(ge=0)
    scope: Scope
    hooks: set[Hook] = Field(max_length=5)
    channel_id: uuid.UUID | None = None
    issue_link: bool = False

    @model_validator(mode="after")
    def validate_channel(self) -> Self:
        if self.channel_id is not None and "tasks" not in self.hooks:
            raise ValueError("Channel alerts require the tasks hook")
        return self


class InstallFile(BaseModel):
    name: str
    destination: str
    kind: Literal["settings", "mcp", "token", "helper", "readme"]
    preview: str | None = None


class InstallPreview(BaseModel):
    files: list[InstallFile]
    binding_id: uuid.UUID | None = None
    url: str | None = None
    expires_at: datetime | None = None


class TerminalApproval(BaseModel):
    challenge: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class TerminalExchange(BaseModel):
    verifier: Grant


class ConfirmInstallation(BaseModel):
    token: Annotated[str, StringConstraints(pattern=r"^syna_pat_[A-Za-z0-9_-]{43}$")]
    installation_id: uuid.UUID


class BindingOut(BaseModel):
    token_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    scope: Scope
    hooks: list[Hook]
    channel_id: uuid.UUID | None


class AlertChannel(BaseModel):
    id: uuid.UUID
    name: str


class HookInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,128}$")]
    summary: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""
    decisions: list[Text] = Field(default_factory=list, max_length=12)
    files: list[Text] = Field(default_factory=list, max_length=24)
    repository: Text | None = None
    branch: Text | None = None
    tasks: list[Text] = Field(default_factory=list, max_length=12)


class StartupContext(BaseModel):
    context: str
    decisions: int
    pages: int
    tasks: int


class SyncedSkillFile(BaseModel):
    path: str
    sha256: Hash
    size: int


class SyncedSkill(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    slug: str
    name: str
    version: int
    content_hash: Hash
    approved_by: str | None
    approved_at: datetime | None
    files: list[SyncedSkillFile]


class SyncedFileContent(BaseModel):
    path: str
    content: str = Field(description="The text, or the standard base64 of an image's bytes.")
    encoding: Literal["text", "base64"] = "text"
    sha256: Hash


class SyncedSkillFiles(BaseModel):
    files: list[SyncedFileContent]


class InstalledSkill(BaseModel):
    skill_id: uuid.UUID
    version_id: uuid.UUID
    content_hash: Hash


class SyncedSkillUsage(BaseModel):
    skills: list[InstalledSkill] = Field(max_length=100)
