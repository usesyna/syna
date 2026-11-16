import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field, StringConstraints

from syna.permissions import UNLIMITED_CLEARANCE
from syna.workspaces.models import FactReviewMode, ProjectVisibility, Role, WorkspaceKind

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=63)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Email = Annotated[EmailStr, AfterValidator(str.lower)]
ClearanceRank = Annotated[
    int, Field(description=f"{UNLIMITED_CLEARANCE} for owners, whose clearance is unlimited.")
]
ProjectRole = Literal[Role.ADMIN, Role.EDITOR, Role.VIEWER]


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    kind: WorkspaceKind
    role: Role = Field(description="Role of the caller in the workspace.")
    clearance_rank: ClearanceRank


class WorkspaceCreate(BaseModel):
    name: Name
    slug: Slug | None = Field(default=None, description="Derived from the name when omitted.")


class WorkspaceUpdate(BaseModel):
    name: Name | None = None
    slug: Slug | None = None


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: Role
    clearance_rank: ClearanceRank
    joined_at: datetime


class MemberUpdate(BaseModel):
    role: Role | None = None
    clearance_rank: int | None = Field(default=None, description="Rank of an existing level.")


class LevelOut(BaseModel):
    id: uuid.UUID
    name: str
    rank: int
    color: str


class LevelCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    rank: int = Field(ge=0, lt=UNLIMITED_CLEARANCE)
    color: Color


class LevelUpdate(BaseModel):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] | None
    ) = None
    color: Color | None = None


class InviteCreate(BaseModel):
    email: Email
    role: Role
    clearance_rank: int = Field(description="Rank of an existing level.")


class InviteCreated(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    clearance_rank: int
    expires_at: datetime
    token: str = Field(description="Shown only once: it is stored hashed.")


class ProjectOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    slug: str
    visibility: ProjectVisibility
    default_level_rank: int
    fact_review_mode: FactReviewMode
    is_default: bool
    role: Role = Field(description="Role of the caller in the project.")


class ProjectCreate(BaseModel):
    name: Name
    slug: Slug | None = Field(default=None, description="Derived from the name when omitted.")
    visibility: ProjectVisibility = ProjectVisibility.WORKSPACE
    default_level_rank: int = Field(description="Rank of an existing level.")
    fact_review_mode: FactReviewMode = FactReviewMode.AUTO


class ProjectUpdate(BaseModel):
    name: Name | None = None
    visibility: ProjectVisibility | None = None
    default_level_rank: int | None = None
    fact_review_mode: FactReviewMode | None = None


class ProjectMemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: Role | None = Field(description="Null when the member keeps their workspace role.")


class ProjectMemberAdd(BaseModel):
    user_id: uuid.UUID
    role: ProjectRole | None = None


class ProjectMemberUpdate(BaseModel):
    role: ProjectRole | None
