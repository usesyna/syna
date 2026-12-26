import uuid
from datetime import date, datetime
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    BaseModel,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from syna.icons import Icon
from syna.permissions import UNLIMITED_CLEARANCE
from syna.workspaces.models import (
    Action,
    Duty,
    FactReviewMode,
    MembershipStatus,
    ProjectVisibility,
    Role,
    RowPageLayout,
    WorkspaceKind,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=63)]


def _known_time_zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Unknown time zone") from None
    return value


TimeZone = Annotated[str, StringConstraints(max_length=64), AfterValidator(_known_time_zone)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Email = Annotated[EmailStr, AfterValidator(str.lower)]
ClearanceRank = Annotated[
    int, Field(description=f"{UNLIMITED_CLEARANCE} for owners, whose clearance is unlimited.")
]
ProjectRole = Literal[Role.ADMIN, Role.EDITOR, Role.VIEWER]


class WorkspacePageDisplay(BaseModel):
    """Display defaults for pages that follow their workspace."""

    full_width: bool = True
    show_subpages: bool = True
    show_backlinks: bool = True
    page_layout: RowPageLayout | None = Field(
        default=None,
        description="Where the pages of rows show their properties. Null follows the instance.",
    )


class ProjectPageDisplay(BaseModel):
    """Display defaults for pages in a project. Null follows the workspace."""

    full_width: bool | None = None
    show_subpages: bool | None = None
    show_backlinks: bool | None = None
    page_layout: RowPageLayout | None = None


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    kind: WorkspaceKind
    icon: str | None = Field(default=None, description="An emoji, or null for none.")
    role: Role = Field(description="Role of the caller in the workspace.")
    clearance_rank: ClearanceRank
    page_display: WorkspacePageDisplay
    is_sample: bool = Field(
        description="Filled with sample content, to try Syna; it can be removed in one action."
    )
    time_zone: str = Field(
        description="IANA time zone of the workspace (`Europe/Rome`), which schedules follow."
    )
    index_direct_messages: bool | None = Field(
        description="Whether direct and group conversations are mirrored into the memory, which "
        "the conversation screens tell everyone about (the other settings are for admins: "
        "`/settings`). Null for a guest, who is never in an audience of the memory."
    )
    duties: list[Duty] = Field(
        default=[],
        description="What the caller administers without being an admin. Empty for a token.",
    )
    role_needed: dict[Action, Role | None] = Field(
        default={},
        description="The role the caller needs, where they do it, for what the workspace lets "
        "only some people do; null when nobody may.",
    )
    guests: Literal["off", "admins", "managers", "groups"] | None = Field(
        description="Who may invite guests and add them to channels (the workspace setting "
        "`guests`), so that the conversation screens offer it only to them. Null for a guest."
    )
    calls: Literal["off", "rooms", "personal", "both", "google_meet"] = Field(
        default="off",
        description="How calls are started in conversations (the workspace setting `calls`), "
        "so that the conversation screens offer them, guests included. `off` when the "
        "setting is `google_meet` and the instance has no Google sign-in.",
    )
    call_room_host: str | None = Field(
        default=None,
        description="The host of the rooms a call opens with `rooms` or `both` (the template "
        "itself stays with the admins).",
    )


class WorkspaceCreate(BaseModel):
    name: Name
    slug: Slug | None = Field(default=None, description="Derived from the name when omitted.")
    time_zone: TimeZone | None = Field(
        default=None, description="IANA time zone (`Europe/Rome`); the instance's when omitted."
    )


class WorkspaceUpdate(BaseModel):
    """Only the fields present in the body change. A null icon removes it."""

    name: Name | None = None
    slug: Slug | None = None
    icon: Icon | None = None
    page_display: WorkspacePageDisplay | None = None


# --- Members ----------------------------------------------------------------


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    avatar_url: str | None = Field(
        default=None, description="The person's profile photo, or null for their initials."
    )
    role: Role
    clearance_rank: ClearanceRank
    status: MembershipStatus = Field(description="A suspended member has no access.")
    account_active: bool = Field(description="False when an instance admin deactivated the user.")
    all_projects: bool = Field(
        default=True,
        description="False: of the projects open to the workspace, the person reaches only "
        "those they were added to. It says nothing for owners and admins, who reach them all.",
    )
    is_external: bool = Field(
        default=False,
        description="From outside the company: sees only the people of their projects and "
        "conversations.",
    )
    joined_at: datetime


class InviteProject(BaseModel):
    """A project the invited person joins when accepting."""

    project_id: uuid.UUID
    role: ProjectRole | None = Field(
        default=None, description="Null keeps the workspace role inside the project."
    )


LastDay = Annotated[
    date | None,
    Field(
        description="The last day, in the time zone of the workspace: from the midnight after "
        "it, nothing is given any more. Null takes the end away; omit it to leave what is there."
    ),
]


class MemberProject(InviteProject):
    """A project a person is added to."""

    ends_on: LastDay = None


class MemberReach(BaseModel):
    """The projects a person is added to, and whether they reach the open ones too."""

    all_projects: bool
    projects: list[MemberProject]
    open_projects: list[uuid.UUID] = Field(
        default=[],
        description="The projects that were open to the workspace. Adding the person to one of "
        "them that is private now answers 409 too.",
    )


class MemberUpdate(BaseModel):
    role: Role | None = None
    clearance_rank: int | None = Field(default=None, description="Rank of an existing level.")
    status: MembershipStatus | None = None
    all_projects: bool | None = Field(
        default=None, description="False limits the person to the projects they are added to."
    )
    projects: list[MemberProject] | None = Field(
        default=None,
        description="Replaces the projects the person is added to, with their role in each.",
    )
    ends_on: LastDay = None
    duties: list[Duty] | None = Field(
        default=None,
        description="Parts of the administration, for an editor or a viewer: `people`, `ai`, "
        "`security`. Only an owner gives them. They hold in the browser, never for a token.",
    )
    is_external: bool | None = Field(
        default=None,
        description="From outside the company: limited to some projects, and sees only the "
        "people of those and of their own conversations.",
    )
    before: MemberReach | None = Field(
        default=None,
        description="With `projects`: what the person reached when it was read. "
        "Answers 409 `member.projects_changed` when it is different now.",
    )


# --- Levels -----------------------------------------------------------------

LevelName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class LevelOut(BaseModel):
    id: uuid.UUID
    name: str
    rank: int
    color: str


class LevelCreate(BaseModel):
    name: LevelName
    rank: int = Field(ge=0, lt=UNLIMITED_CLEARANCE)
    color: Color


class LevelUpdate(BaseModel):
    name: LevelName | None = None
    color: Color | None = None


# --- Invites ----------------------------------------------------------------


GroupIds = Annotated[
    list[uuid.UUID],
    Field(max_length=100, description="The groups the person is put in when they accept."),
]


IsExternal = Annotated[
    bool,
    Field(
        description="An external person knows only the people of their projects and "
        "conversations: a viewer or an editor limited to some projects."
    ),
]


class InviteCreate(BaseModel):
    email: Email
    role: Role
    clearance_rank: int = Field(description="Rank of an existing level.")
    projects: list[InviteProject] = []
    group_ids: GroupIds = []
    all_projects: bool = Field(
        default=True,
        description="False: the person reaches only `projects` and those of their groups, not "
        "every project open to the workspace. Owners and admins always reach them all.",
    )
    is_external: IsExternal = False


class InviteBulkCreate(BaseModel):
    emails: list[Email] = Field(min_length=1, max_length=100)
    role: Role
    clearance_rank: int = Field(description="Rank of an existing level.")
    projects: list[InviteProject] = []
    group_ids: GroupIds = []
    all_projects: bool = Field(
        default=True,
        description="False: the person reaches only `projects` and those of their groups, not "
        "every project open to the workspace. Owners and admins always reach them all.",
    )
    is_external: IsExternal = False


class InviteReach(BaseModel):
    """What an invitation would give, before it is sent."""

    role: Role
    clearance_rank: int = Field(description="Rank of an existing level.")
    projects: list[InviteProject] = []
    group_ids: GroupIds = []
    all_projects: bool = True
    is_external: IsExternal = False


class InviteReachOut(BaseModel):
    """What the person will have once in, also by the groups. The projects open to the
    workspace are left out when only that opens them."""

    role: Role
    clearance_rank: int
    projects: list[InviteProject] = Field(
        description="A null role is the one in the workspace, `role`."
    )
    hidden_projects: int = Field(
        description="Projects the groups open that the caller does not reach."
    )
    full_group_ids: list[uuid.UUID] = Field(
        description="The groups with no place left: the person comes in without them."
    )


class InviteOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    clearance_rank: int
    projects: list[InviteProject]
    group_ids: list[uuid.UUID] = Field(default=[], description="The groups they are put in.")
    all_projects: bool = True
    is_external: bool = False
    conversation_ids: list[uuid.UUID] = Field(
        default_factory=list, description="Guests: the conversations they join on acceptance."
    )
    invited_by_name: str | None
    created_at: datetime
    expires_at: datetime


class InviteAssignments(BaseModel):
    count: int = Field(description="Rows assigned to the invited person that the caller can read.")


class InvitedPerson(BaseModel):
    """Who a person property names with the id of an invitation instead of an account."""

    id: uuid.UUID
    state: Literal["pending", "expired", "invited", "joined"] = Field(
        description="`joined`: read `user_id` in its place. `invited`: they have not joined yet; "
        "whether the invitation is `pending` or `expired`, and its `email`, is only for who can "
        "see the invitations."
    )
    email: str | None = None
    user_id: uuid.UUID | None = None


class InviteCreated(InviteOut):
    token: str = Field(description="Shown only once: it is stored hashed.")
    link: str = Field(description="Invitation link, `<public base URL>/invite/<token>`.")
    emailed: bool = Field(
        default=False,
        description="Whether the invitation is being sent by e-mail (SMTP configured and an "
        "address that receives e-mail). Otherwise, share the link.",
    )


class InviteSkipped(BaseModel):
    email: str
    reason: Literal["already_member"]


class InviteBulkResult(BaseModel):
    invites: list[InviteCreated]
    skipped: list[InviteSkipped]


# --- Projects ---------------------------------------------------------------


VerificationDays = Literal[0, 30, 90, 180]


class ProjectOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    slug: str
    icon: str | None = Field(default=None, description="An emoji, or null for none.")
    visibility: ProjectVisibility
    default_level_rank: int
    fact_review_mode: FactReviewMode
    verification_days: VerificationDays = Field(default=90, description="Zero means never expires.")
    verification_reset_on_edit: bool = False
    is_default: bool
    archived: bool = Field(
        default=False,
        description="Put away: left out of the sidebar and the lists, still readable and "
        "found by search.",
    )
    page_display: ProjectPageDisplay
    role: Role = Field(description="Role of the caller in the project.")


ProjectTemplateId = Literal["client", "release", "planning"]


class UseProjectTemplate(BaseModel):
    id: ProjectTemplateId | uuid.UUID = Field(
        description="A built-in template, or the id of a template saved from a project."
    )
    language: Literal["en", "it"] = "en"
    skip: list[str] = Field(
        default_factory=list,
        max_length=16,
        description=(
            "Parts to leave out: page ids after the first, `database` or `automations`. "
            "The first page is always created. A saved template leaves out only `automations`."
        ),
    )


class ProjectCreate(BaseModel):
    name: Name
    slug: Slug | None = Field(default=None, description="Derived from the name when omitted.")
    icon: Icon | None = None
    visibility: ProjectVisibility | SkipJsonSchema[None] = Field(
        default=None,
        description="`private` when omitted with a template, so people are added once it is "
        "ready; `workspace` otherwise.",
    )
    default_level_rank: int = Field(description="Rank of an existing level.")
    fact_review_mode: FactReviewMode = FactReviewMode.AUTO
    template: UseProjectTemplate | None = Field(
        default=None, description="Start the project with the parts of a template."
    )

    @model_validator(mode="after")
    def _visibility_is_not_null(self) -> Self:
        # Only an omitted visibility takes the template-dependent default.
        if "visibility" in self.model_fields_set and self.visibility is None:
            raise ValueError("visibility cannot be null")
        return self


class ProjectUpdate(BaseModel):
    """Only the fields present in the body change. A null icon removes it."""

    name: Name | None = None
    icon: Icon | None = None
    visibility: ProjectVisibility | None = None
    default_level_rank: int | None = None
    fact_review_mode: FactReviewMode | None = None
    page_display: ProjectPageDisplay | None = None
    verification_days: VerificationDays | None = None
    verification_reset_on_edit: bool | None = None
    archived: bool | None = Field(
        default=None, description="Not for the default project, which receives new captures."
    )
    confirm_widening: bool = Field(
        default=False,
        description="Required to change the visibility from `private` to `workspace`: it "
        "gives every member of the workspace access. Preview it first with `dry_run`.",
    )
    dry_run: bool = Field(
        default=False, description="Change nothing; return what the visibility change would do."
    )


class AudienceGain(BaseModel):
    role: Role
    clearance_rank: int
    count: int = Field(description="Members with this role and clearance who gain access.")


class ProjectVisibilityChange(BaseModel):
    """Who gains access to the project with a visibility change (nobody when narrowing)."""

    from_visibility: ProjectVisibility
    to_visibility: ProjectVisibility
    gained_total: int
    gained_access: list[AudienceGain] = Field(
        description="Members who reach the project only after the change, counted by their "
        "role and clearance, without names. They read its content up to their clearance."
    )


class StayingFile(BaseModel):
    """A file of the project left that the moved pages show, but that other content uses."""

    id: uuid.UUID = Field(description="The attachment, as in the file blocks of the pages.")
    name: str | None = Field(
        description="Null for a file the mover cannot open or kept to the audience of its source."
    )
    reason: Literal["used", "widening"] = Field(
        description="Why it stays: `used` by pages or sources outside the move, or `widening` "
        "because moving it would show it to more people."
    )


class ContentMoveChange(BaseModel):
    """Who gains access when content moves to another project (pages, whiteboards)."""

    from_project_id: uuid.UUID
    to_project_id: uuid.UUID
    items: int = Field(description="How many pages (the subtree) or whiteboards move.")
    gained_total: int
    gained_access: list[AudienceGain] = Field(
        description="Members who read some of the moved content only after the move, counted "
        "by their role in the target project and their clearance, without names."
    )
    widening: bool = Field(
        description="Whether the move needs `confirm_widening`: somebody gains access, or the "
        "content leaves a private project for one open to the whole workspace (everyone "
        "who joins later gains access too)."
    )
    files_staying: list[StayingFile] = Field(
        default_factory=list,
        description="Files the moved pages show that stay in the project they leave, because "
        "pages that stay or other content there use them, or because moving them would show "
        "them to more people; each says why. The others move with the pages.",
    )
    site_offline: str | None = Field(
        default=None,
        description="The address of the published site of the project left behind when its "
        "start page moves: the site goes offline until it gets another start page.",
    )


class ProjectUpdated(ProjectOut):
    """The project after the change, or as it is for a ``dry_run``."""

    applied: bool = Field(description="False for a dry run: nothing changed.")
    visibility_change: ProjectVisibilityChange | None = Field(
        description="Present when the body changes the visibility."
    )


class ProjectMemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: Role | None = Field(
        description="Of who was added by hand, null when they keep their workspace role; of "
        "who is here by a group, the role it gives."
    )
    all_projects: bool = Field(
        description="False when they reach this project only because they were added to it."
    )
    by_hand: bool = Field(
        default=True, description="Added here. False: only a group opens the project to them."
    )
    ends_on: date | None = Field(
        default=None, description="The last day of who was added by hand, when there is one."
    )
    groups: list[str] = Field(
        default=[], description="The groups they are in that open this project."
    )


class ProjectMemberAdd(BaseModel):
    user_id: uuid.UUID
    role: ProjectRole | None = None
    ends_on: LastDay = None


class ProjectMemberUpdate(BaseModel):
    role: ProjectRole | None = Field(
        default=None,
        description="Null gives them the workspace role; omit it to leave what is there.",
    )
    ends_on: LastDay = None


# --- Access overview --------------------------------------------------------


class AccessProject(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    visibility: ProjectVisibility
    default_level_rank: int


class AccessGrant(BaseModel):
    project_id: uuid.UUID
    role: Role = Field(description="Effective role of the member inside the project.")
    added: bool = Field(
        default=False,
        description="They were added to the project by hand, beside belonging to the workspace.",
    )
    own_role: Role | None = Field(
        default=None,
        description="The role given to them by hand in this project. Null: the workspace role "
        "applies.",
    )
    ends_on: date | None = Field(
        default=None, description="Their last day in the project as added by hand."
    )
    added_by: str | None = Field(default=None, description="Who added them by hand.")
    group_ids: list[uuid.UUID] = Field(
        default=[], description="The groups they are in that open the project."
    )


class AccessGroup(BaseModel):
    """A group and what it gives beside projects."""

    id: uuid.UUID
    name: str
    role: Role | None
    clearance_rank: int | None
    projects: dict[uuid.UUID, Role] = Field(description="The role it gives in each project.")


class AccessPlace(BaseModel):
    group_id: uuid.UUID
    is_responsible: bool
    ends_on: date | None


class AccessMember(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: Role
    clearance_rank: ClearanceRank
    status: MembershipStatus
    account_active: bool
    all_projects: bool = Field(
        description="False when the member reaches only the projects they were added to."
    )
    given_role: Role = Field(
        description="The role given to the person. `role` is higher when a group gives more."
    )
    given_clearance_rank: ClearanceRank
    is_external: bool = Field(
        description="From outside the company: sees only the people of their projects and "
        "conversations."
    )
    ends_on: date | None = Field(description="Their last day in the workspace.")
    duties: list[Duty] = Field(default=[], description="What they administer.")
    groups: list[AccessPlace] = Field(default=[], description="The groups they are in.")
    projects: list[AccessGrant] = Field(
        description="Projects the member reaches, up to their clearance. Empty without access."
    )


class Seats(BaseModel):
    members: int = Field(description="Members of the workspace, guests excluded.")
    guests: int = Field(description="Guests: people who only take part in some conversations.")


class AccessOverview(BaseModel):
    """Who reaches what: read it by member or by project."""

    projects: list[AccessProject]
    members: list[AccessMember]
    groups: list[AccessGroup] = []
    seats: Seats
