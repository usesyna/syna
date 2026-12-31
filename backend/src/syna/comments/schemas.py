import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from syna.comments.models import CommentAgent, SuggestionAction, SuggestionStatus
from syna.memory.schemas import RelatedItem
from syna.pages.schemas import PageMention

# --- Comment body -----------------------------------------------------------
# Inline content in the ProseMirror JSON shape of the page editor: formatted
# text, line breaks and the reference nodes of ``syna.pages.document``.

MAX_BODY_NODES = 500
MAX_BODY_CHARACTERS = 10_000


class CommentPlainMark(BaseModel):
    type: Literal["bold", "italic", "underline", "strike", "code"]


class CommentLinkAttrs(BaseModel):
    href: Annotated[str, StringConstraints(max_length=2048, pattern=r"^(https?://|mailto:)")]


class CommentLinkMark(BaseModel):
    type: Literal["link"]
    attrs: CommentLinkAttrs


CommentMark = Annotated[CommentPlainMark | CommentLinkMark, Field(discriminator="type")]


class CommentText(BaseModel):
    type: Literal["text"]
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_BODY_CHARACTERS)]
    marks: list[CommentMark] = Field(default_factory=list, max_length=6)


class CommentLineBreak(BaseModel):
    type: Literal["hardBreak"]


class CommentUserMentionAttrs(BaseModel):
    userId: uuid.UUID  # The attribute names of the editor.


class CommentUserMention(BaseModel):
    type: Literal["userMention"]
    attrs: CommentUserMentionAttrs


class CommentPageMentionAttrs(BaseModel):
    pageId: uuid.UUID


class CommentPageMention(BaseModel):
    type: Literal["pageMention"]
    attrs: CommentPageMentionAttrs


class CommentCitationAttrs(BaseModel):
    itemId: uuid.UUID


class CommentCitation(BaseModel):
    type: Literal["memoryCitation"]
    attrs: CommentCitationAttrs


CommentNode = Annotated[
    CommentText | CommentLineBreak | CommentUserMention | CommentPageMention | CommentCitation,
    Field(discriminator="type"),
]


def _check_body(body: list[CommentNode]) -> list[CommentNode]:
    text = "".join(node.text for node in body if isinstance(node, CommentText))
    if len(text) > MAX_BODY_CHARACTERS:
        raise ValueError(f"A comment holds at most {MAX_BODY_CHARACTERS} characters")
    if not text.strip() and all(isinstance(node, CommentText | CommentLineBreak) for node in body):
        raise ValueError("A comment cannot be empty")
    return body


CommentBody = Annotated[
    list[CommentNode],
    Field(min_length=1, max_length=MAX_BODY_NODES),
    AfterValidator(_check_body),
]


# --- Requests ---------------------------------------------------------------

TargetType = Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,32}$")]


class CommentAnchor(BaseModel):
    quote: Annotated[str, StringConstraints(min_length=1, max_length=1000)] = Field(
        description="The passage as it reads now: shown when the anchor is gone."
    )


class CommentBlockAnchor(BaseModel):
    block_id: str = Field(
        min_length=1, max_length=64, description="The id of the whole page block."
    )


class CommentThreadCreate(BaseModel):
    id: uuid.UUID | None = Field(
        default=None,
        description="Optional id chosen by the client, so that the editor can write the "
        "`commentAnchor` mark with it before the thread is created.",
    )
    target_type: TargetType = Field(description="`page` or `memory_item`.")
    target_id: uuid.UUID
    anchor: CommentAnchor | CommentBlockAnchor | None = Field(
        default=None, description="Null for a thread on the whole target."
    )
    body: CommentBody


class SuggestionCreate(BaseModel):
    """A suggested edit of one top-level block of a page."""

    block_id: str = Field(min_length=1, max_length=64)
    action: SuggestionAction = SuggestionAction.REPLACE
    markdown: Annotated[str, StringConstraints(max_length=20_000)] | None = Field(
        default=None, description="The new text, in Markdown. Required, except with `delete`."
    )
    before: str | None = Field(
        default=None,
        description="The text the edit started from, as `suggestion-source` gave it: 409 "
        "`suggestion.stale` when the block reads otherwise by now.",
    )
    note: CommentBody | None = Field(default=None, description="Why, as a first comment.")

    @model_validator(mode="after")
    def _text(self) -> Self:
        if (self.markdown is None) != (self.action is SuggestionAction.DELETE):
            raise ValueError("Give markdown, except with delete")
        if self.markdown is not None and not self.markdown.strip():
            raise ValueError("The markdown is empty: suggest to delete the block instead")
        return self


class CommentAnchorWrite(BaseModel):
    """Where a thread's passage is in the page, for the server to mark it."""

    block_id: str = Field(
        min_length=1, max_length=64, description="The `id` of the `blockContainer` of the passage."
    )
    start: int = Field(
        ge=0, description="Position of the passage in the text of the block, in UTF-16 units."
    )
    end: int = Field(gt=0, description="Where the passage ends: `end` > `start`.")

    @model_validator(mode="after")
    def _a_passage(self) -> Self:
        if self.end <= self.start:
            raise ValueError("The end of a passage comes after its start")
        return self


class CommentWrite(BaseModel):
    """A reply, or the new text of a comment."""

    body: CommentBody


# --- Responses --------------------------------------------------------------


class CommentUser(BaseModel):
    id: uuid.UUID
    name: str
    invited: Literal["pending", "expired", "invited"] | None = Field(
        default=None,
        description="For a person mentioned who has not joined yet, by the id of the invitation: "
        "`pending` or `expired`, with the address as `name`, for who can see the invitations; "
        "`invited` for the others.",
    )


class CommentReactionCount(BaseModel):
    emoji: str
    count: int
    mine: bool = Field(description="Whether the caller reacted with this emoji.")


class CommentOrigin(BaseModel):
    author: str


class CommentOut(BaseModel):
    id: uuid.UUID
    thread_id: uuid.UUID
    author: CommentUser | None = Field(description="Null when the account was deleted.")
    origin: CommentOrigin | None = Field(
        default=None,
        description="Of a comment brought in from another product, who wrote it there, when they "
        "have no account here: a name to show as text.",
    )
    body: list[CommentNode] | None = Field(description="Null for a deleted comment (tombstone).")
    deleted: bool
    edited_at: datetime | None
    created_at: datetime
    reactions: list[CommentReactionCount]
    agent: CommentAgent | None = Field(
        default=None,
        description="Set when an agent wrote the text, or its last edit, for its author: "
        "`mcp` through MCP, `token` through the API with an access token, `assistant` the "
        "assistant once its author confirmed it.",
    )
    agent_client: str | None = Field(
        default=None, description="The name the agent's client gave, when it gave one."
    )
    can_edit: bool
    can_delete: bool = Field(description="The author, or an admin of the target's project.")


class CommentCitedItem(BaseModel):
    """A memory item cited in a comment, as the caller may see it."""

    item_id: uuid.UUID = Field(description="The id written in the comment.")
    item: RelatedItem


class CommentReferences(BaseModel):
    """What the comments of the answer mention, resolved for the caller.

    A page or an item the caller cannot read is a placeholder without a title.
    """

    users: list[CommentUser]
    pages: list[PageMention]
    items: list[CommentCitedItem]


class SuggestionSource(BaseModel):
    markdown: str | None = Field(
        description="The block as Markdown; null when it cannot be rewritten as text."
    )


class CommentSuggestionOut(BaseModel):
    """The edit a thread proposes. Links the caller cannot open are left out of the texts."""

    action: SuggestionAction
    status: SuggestionStatus
    before: str = Field(description="The block as it read, in Markdown.")
    after: str | None = Field(description="The new text; null to delete the block.")
    can_accept: bool


class CommentThreadOut(BaseModel):
    id: uuid.UUID
    target_type: str
    target_id: uuid.UUID
    anchored: bool
    quote: str | None = Field(description="Anchored threads: the passage when it was opened.")
    block_id: str | None = Field(default=None, description="The id of an anchored page block.")
    detached: bool = Field(description="The anchored passage or block is no longer there.")
    status: Literal["open", "resolved"]
    created_by: CommentUser | None
    created_at: datetime
    resolved_at: datetime | None
    resolved_by: CommentUser | None
    last_activity_at: datetime
    comment_count: int = Field(description="Comments not deleted.")
    comments: list[CommentOut] = Field(description="The first comments, oldest first.")
    more_comments: bool = Field(
        description="More comments follow: list them with /comment-threads/{id}/comments."
    )
    can_resolve: bool
    suggestion: CommentSuggestionOut | None = None


class CommentThreadPage(BaseModel):
    items: list[CommentThreadOut]
    next_cursor: uuid.UUID | None = Field(
        description="Pass it as `cursor` for the next, older threads. Null on the last page."
    )
    references: CommentReferences


class CommentPage(BaseModel):
    items: list[CommentOut]
    next_cursor: uuid.UUID | None = Field(
        description="Pass it as `after` for the next comments. Null on the last page."
    )
    references: CommentReferences


class CommentThreadDetail(BaseModel):
    thread: CommentThreadOut
    references: CommentReferences


class CommentThreadCreated(CommentThreadDetail):
    mentioned_without_access: list[CommentUser] = Field(
        description="People mentioned who cannot read the target: they were not notified. "
        "Tell the author."
    )


class CommentPosted(BaseModel):
    comment: CommentOut
    references: CommentReferences
    mentioned_without_access: list[CommentUser] = Field(
        description="People mentioned who cannot read the target: they were not notified."
    )


class CommentCount(BaseModel):
    target_type: str
    target_id: uuid.UUID
    open: int
    resolved: int


class MyCommentThread(BaseModel):
    """A thread the caller started, replied to or was mentioned in, on something they can
    read now."""

    id: uuid.UUID
    target_type: str
    target_id: uuid.UUID
    workspace_id: uuid.UUID
    title: str | None = Field(
        description="The title of the page or item, as the caller may read it."
    )
    target_kind: str | None = Field(
        description="The kind of the page (`doc`, `database`, `row`) or of the memory item "
        "(`source`, `fact`)."
    )
    status: Literal["open", "resolved"]
    anchored: bool
    quote: str | None = Field(description="The passage the thread was opened on, if any.")
    mentioned: bool = Field(description="Whether a comment of the thread mentions the caller.")
    comment_count: int
    last_comment: CommentOut | None = Field(description="The latest comment that was not deleted.")
    last_activity_at: datetime
    last_read_at: datetime | None = Field(
        description="Up to when the caller has read the thread; null when never."
    )
    unread_count: int = Field(
        description="Comments of other people written after `last_read_at`, not deleted."
    )


class MyCommentThreadPage(BaseModel):
    items: list[MyCommentThread] = Field(description="Latest activity first.")
    next_cursor: uuid.UUID | None = Field(
        description="Pass it as `cursor` for the next page; null on the last one."
    )
    unread_count: int = Field(
        description="How many threads have unread comments, among the 200 threads of the caller "
        "most recently active that match `status` and that they can read."
    )
    references: CommentReferences = Field(
        description="What the last comments mention, resolved for the caller."
    )
