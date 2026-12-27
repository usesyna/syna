import uuid
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
)

from syna.auth.models import SessionMethod
from syna.workspaces.models import Role
from syna.workspaces.schemas import Email, Name, TimeZone, WorkspaceOut

Password = Annotated[str, StringConstraints(min_length=8, max_length=256)]
Language = Literal["en", "it"]
# What the Syna app runs on.
AppPlatform = Literal["ios", "ipados", "macos", "android"]
# The size of the interface text, in percent of the default.
TextSize = Literal[90, 100, 110, 125]


class IdentityProviderOption(BaseModel):
    id: uuid.UUID
    name: str


class AuthStatus(BaseModel):
    setup_required: bool = Field(description="True while the instance has no account.")
    identity_providers: list[IdentityProviderOption] = Field(
        description=(
            'Enabled single sign-on providers: offer "Continue with <name>", which navigates '
            "to `/api/v1/auth/oidc/{id}/start`."
        )
    )


class SetupRequest(BaseModel):
    setup_token: str = Field(
        description="From SYNA_SETUP_TOKEN, the API log at startup or `syna admin setup-token`."
    )
    email: Email
    name: Name
    password: Password


class LoginRequest(BaseModel):
    email: Email
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    avatar_url: str | None = Field(
        default=None, description="The person's profile photo, or null for their initials."
    )
    is_instance_admin: bool
    language: Language | None = Field(description="Null: the language of the browser.")
    text_size: TextSize = Field(
        description="Size of the interface text, in percent of the default."
    )
    time_zone: str | None = Field(
        default=None, description="Where the person's device says they are; null until it did."
    )
    two_step_enabled: bool
    has_password: bool = Field(
        description="False for an account created through single sign-on that has no password."
    )


class ProfileUpdate(BaseModel):
    """Fields left out keep their value."""

    name: Name | None = None
    language: Language | None = Field(
        default=None, description="Null: follow the language of the browser."
    )
    text_size: TextSize | None = Field(
        default=None, description="Size of the interface text, in percent of the default."
    )
    time_zone: TimeZone | None = Field(
        default=None,
        description="Where the person's device says they are (IANA name): the people of their "
        "workspaces see what time it is for them.",
    )


class PasswordChange(BaseModel):
    current_password: str | None = Field(
        default=None, description="Required when the account has a password."
    )
    new_password: Password


class SessionApp(BaseModel):
    """The device of a session of the Syna app."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    platform: AppPlatform
    last_seen_at: datetime = Field(description="To within the quarter of an hour.")


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime = Field(description="When the person signed in.")
    expires_at: datetime
    method: SessionMethod = Field(description="How the person signed in.")
    current: bool = Field(description="The session making this request.")
    app: SessionApp | None = Field(
        default=None, description="Only for the Syna app: the device it is on."
    )


class TwoStepRequiredWorkspace(BaseModel):
    id: uuid.UUID
    name: str


class Me(BaseModel):
    user: UserOut
    workspaces: list[WorkspaceOut] = Field(
        description="Workspaces the current credential can reach, with the caller's role."
    )
    workspaces_requiring_two_step: list[TwoStepRequiredWorkspace] = Field(
        description=(
            "Workspaces of the caller that stay out of reach until they turn on two-step "
            "verification."
        )
    )


class TwoStepLogin(BaseModel):
    challenge: str = Field(description="From the `auth.two_step_required` error of the sign-in.")
    code: str = Field(
        max_length=64, description="A code from the authenticator app, or a recovery code."
    )


class TwoStepStatus(BaseModel):
    enabled: bool
    enabled_at: datetime | None
    recovery_codes_left: int


class TwoStepSetupStart(BaseModel):
    password: str


class TwoStepSetup(BaseModel):
    secret: str = Field(description="Base32 secret, for typing it into the app by hand.")
    otpauth_uri: str = Field(description="The `otpauth://` URI to show as a QR code.")


class TwoStepCode(BaseModel):
    code: str = Field(max_length=64, description="A code from the authenticator app.")


class TwoStepChange(BaseModel):
    password: str
    code: str = Field(
        max_length=64, description="A code from the authenticator app, or a recovery code."
    )


class RecoveryCodes(BaseModel):
    recovery_codes: list[str] = Field(
        description="Shown only once: each one signs in once in place of a code."
    )


class InviteInfoProject(BaseModel):
    id: uuid.UUID
    name: str
    role: Role | None = Field(description="Null: the workspace role applies in the project.")


class InviteInfo(BaseModel):
    workspace_id: uuid.UUID
    workspace_slug: str
    workspace_name: str
    email: str
    role: Role
    projects: list[InviteInfoProject] = Field(
        description="Projects the invite adds the person to. Deleted ones are left out."
    )
    open_projects: int = Field(
        default=0,
        description="How many other projects the role opens: those open to the whole workspace, "
        "or all of them for an admin.",
    )
    all_projects: bool = Field(
        default=True,
        description="False when the person will reach only the projects listed here.",
    )
    is_external: bool = Field(
        default=False,
        description="They will see only the people of their projects and conversations.",
    )
    invited_by_name: str | None
    expires_at: datetime
    account_exists: bool = Field(
        description="True when the invited email already has an account: log in, then accept."
    )


class InviteAccept(BaseModel):
    """Name and password are required only when the caller is not logged in."""

    name: Name | None = None
    password: Password | None = None


class TokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    workspace_id: uuid.UUID | None = Field(description="Null: every workspace of the owner.")
    read_only: bool
    project_ids: list[uuid.UUID] | None = Field(description="Null: every reachable project.")
    max_level_rank: int | None = Field(description="Null: up to the clearance of the owner.")
    include_conversations: bool = Field(
        description="Whether the token receives conversation text; off: none at all."
    )
    expires_at: datetime | None
    last_used_at: datetime | None
    mcp_calls: int = Field(description="Tool calls made through the MCP server with this token.")
    last_mcp_client: str | None
    suffix: str | None = Field(description="The last four characters, when available.")
    created_at: datetime
    oauth: bool = Field(
        default=False,
        description=(
            "An app connected with OAuth: it works on the MCP server only, and `expires_at` "
            "moves forward each time the app renews its access."
        ),
    )
    automations: int = Field(
        default=0,
        description="Automations of yours written with this token that are on and not paused.",
    )


class TokenCreate(BaseModel):
    name: Name
    workspace_id: uuid.UUID | None = None
    read_only: bool = False
    project_ids: list[uuid.UUID] | None = Field(
        default=None, min_length=1, description="Limit the token to these projects."
    )
    max_level_rank: int | None = Field(
        default=None, ge=0, description="Highest confidentiality level the token can reach."
    )
    include_conversations: bool = Field(
        default=False,
        description=(
            "Let the token read the conversations its owner reads. Off: the token never "
            "receives conversation text, including what public channels contribute to memory."
        ),
    )
    expires_at: AwareDatetime | None = None


class TokenCreated(TokenOut):
    token: str = Field(description="Shown only once: it is stored hashed.")


# --- Identity providers -----------------------------------------------------


def _issuer(value: str) -> str:
    parts = urlsplit(value)
    local = parts.hostname in ("localhost", "127.0.0.1")
    if not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise ValueError("the issuer must be an https URL")
    if not parts.hostname or parts.query or parts.fragment:
        raise ValueError("the issuer must be a URL without query or fragment")
    return value


def _scopes(value: list[str]) -> list[str]:
    if not {"openid", "email"} <= set(value):
        raise ValueError("the scopes must include openid and email")
    return list(dict.fromkeys(value))


Issuer = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=500), AfterValidator(_issuer)
]
Scopes = Annotated[
    list[Annotated[str, StringConstraints(pattern=r"^[!#-\[\]-~]{1,64}$")]],
    AfterValidator(_scopes),
]
Domain = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        max_length=253,
        pattern=r"^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?)+$",
    ),
    AfterValidator(str.lower),
]
ClientId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
ClientSecret = Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class IdentityProviderOut(BaseModel):
    """The client secret is never returned."""

    id: uuid.UUID
    name: str
    issuer: str
    client_id: str
    scopes: list[str]
    allowed_domains: list[str] = Field(
        description=(
            "People with an email of these domains get an account on their first sign-in, "
            "and existing accounts of these domains can sign in through this provider."
        )
    )
    enabled: bool
    redirect_uri: str = Field(description="To register at the provider for this client.")
    created_at: datetime
    updated_at: datetime


class IdentityProviderCreate(BaseModel):
    name: Name = Field(description='Shown on the sign-in page: "Continue with <name>".')
    issuer: Issuer
    client_id: ClientId
    client_secret: ClientSecret
    scopes: Scopes = ["openid", "email", "profile"]
    allowed_domains: list[Domain] = []
    enabled: bool = True


class IdentityProviderUpdate(BaseModel):
    """Fields left out keep their value."""

    name: Name | None = None
    issuer: Issuer | None = None
    client_id: ClientId | None = None
    client_secret: ClientSecret | None = None
    scopes: Scopes | None = None
    allowed_domains: list[Domain] | None = None
    enabled: bool | None = None
