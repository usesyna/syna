import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from syna.pages.models import PageKind
from syna.sharing.schemas import PublicPage
from syna.workspaces.models import Role

# ``GrantAccess.EDIT`` is left out on purpose.
Access = Literal["read", "comment"]

AccessReason = Literal["workspace_admin", "project", "workspace", "chosen", "shared"]


class PageGrantWrite(BaseModel):
    access: Access = "read"
    include_inside: bool = Field(
        default=False,
        description="Whether the person also reads the pages inside this one, those added "
        "later too, up to their clearance. The rows of a database always go with it.",
    )
    expires_at: AwareDatetime | None = None


class GrantVia(BaseModel):
    page_id: uuid.UUID
    title: str


class GrantOut(BaseModel):
    id: uuid.UUID
    access: Access
    include_inside: bool
    expires_at: datetime | None
    expired: bool = Field(description="Past its expiry date: it opens nothing any more.")
    stopped: bool = Field(
        default=False,
        description="Who shared it does not read the page any more: it opens nothing until "
        "somebody who may share it confirms it, by saving it again.",
    )
    via: GrantVia | None = Field(
        default=None, description="The page it was given with, when it is not this one."
    )


class PersonWithAccess(BaseModel):
    user_id: uuid.UUID
    name: str
    avatar_url: str | None
    external: bool = Field(description="A guest, from outside the workspace.")
    reason: AccessReason = Field(
        description="`workspace_admin`: owners and admins of the workspace read every project; "
        "`project`: they were added to the project; `workspace`: the project is open to the "
        "workspace; `chosen`: one of the people the page is kept for; `shared`: this page, or "
        "one it is inside of, was shared with them (`grant`)."
    )
    role: Role | None = Field(description="Their role in the project; null when `shared`.")
    grant: GrantOut | None = None


class PageAccessList(BaseModel):
    """Who can see a page and why."""

    people: list[PersonWithAccess]
    hidden_people: int = Field(
        default=0, description="How many more there are whom the caller may not know of."
    )
    can_share_with_guests: bool
    can_share_with_members: bool = Field(
        description="Databases only: with members who do not have the project."
    )
    can_remove: bool
    limited_to: list[uuid.UUID] | None = Field(
        default=None,
        description="Databases only: the people of the project it is kept for, besides its "
        "admins; null when the whole project reads it.",
    )
    can_limit: bool = Field(
        default=False,
        description="Whether the caller may change `limited_to`, with `restricted_to` of "
        "`PATCH /databases/{database_id}`.",
    )


class GrantCandidate(BaseModel):
    user_id: uuid.UUID
    name: str
    avatar_url: str | None
    external: bool
    cleared: bool = Field(
        description="Whether their clearance covers the level of the page: without it, it "
        "cannot be shared with them."
    )


class WorkspaceGrant(BaseModel):
    user_id: uuid.UUID
    page_id: uuid.UUID
    project_id: uuid.UUID
    title: str
    icon: str | None
    kind: PageKind
    grant: GrantOut


class SharedPage(BaseModel):
    """A page or a database shared with the caller."""

    id: uuid.UUID = Field(description="Read it with /shared-pages/{id}.")
    page_id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    icon: str | None
    kind: PageKind
    can_comment: bool
    expires_at: datetime | None


class SharedPageRead(BaseModel):
    """A page as the person it was shared with reads it: like a page of a public link, with
    its files at /shared-pages/{id}/pages/{page_id}/attachments/{attachment_id}."""

    page: PublicPage
    can_comment: bool
    expires_at: datetime | None


class GuestComment(BaseModel):
    id: uuid.UUID
    author: str | None = Field(description="Null when the account was deleted.")
    mine: bool
    text: str = Field(
        description="As plain text. People who take no part in the discussion and pages that "
        "were not shared are left out, without a name."
    )
    created_at: datetime


class GuestDiscussion(BaseModel):
    """A discussion the caller opened on a page shared with them."""

    id: uuid.UUID
    resolved: bool
    comments: list[GuestComment]


class GuestCommentWrite(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
