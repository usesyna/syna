"""Request and response bodies of the messaging API.

The ``*Out`` models that also travel in realtime events are the same for every
recipient: what depends on who is looking (the membership of the caller, their
saved messages) lives in separate fields that events leave empty.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from syna.memory.access import ReferenceState
from syna.messaging.models import (
    AuthorKind,
    ConversationKind,
    NotificationKind,
    NotifyLevel,
    TranscriptState,
)
from syna.permissions import Role
from syna.realtime import Presence

ChannelName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Topic = Annotated[str, StringConstraints(strip_whitespace=True, max_length=250)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Welcome = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]

# --- Conversations ----------------------------------------------------------


class MembershipOut(BaseModel):
    """What the caller is and keeps in a conversation they are a member of."""

    is_manager: bool
    last_read_seq: int = Field(description="`seq` of the last message the caller has read.")
    unread_count: int = Field(
        description="Messages of the main timeline after the read position, written by "
        "others. Counted up to 1000."
    )
    mention_count: int = Field(description="Unread notifications that mention the caller.")
    notify: NotifyLevel
    muted: bool
    muted_until: datetime | None = Field(
        default=None, description="Muted until this time; `muted` mutes for ever."
    )
    joined_at: datetime
    welcome_pending: bool = Field(
        default=False, description="Joined and has not closed the welcome of the channel yet."
    )


class ConversationParticipantOut(BaseModel):
    user_id: uuid.UUID
    name: str
    avatar_url: str | None = Field(
        default=None, description="The person's profile photo, or null for their initials."
    )


class ConversationOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: ConversationKind
    is_private: bool = Field(
        description="A private channel is readable only by its members. Direct and group "
        "conversations are always private."
    )
    project_id: uuid.UUID | None = Field(description="The project of a channel.")
    level_rank: int | None = Field(description="The confidentiality level of a channel.")
    page_id: uuid.UUID | None = Field(
        default=None,
        description="The database row this channel is the conversation of, if any: it has the "
        "name of the row and is read by who can open it.",
    )
    name: str | None = Field(description="Channels only.")
    topic: str
    description: str
    exclude_from_memory: bool = Field(
        description="True when the messages of the conversation are kept out of memory."
    )
    show_in_all_workspaces: bool = Field(
        default=False,
        description="A channel its members also find in the list of every other workspace "
        "they open. Direct and group conversations always are. Who reads it does not change.",
    )
    managers_post: bool = Field(
        default=False,
        description="An announcement channel: only its managers start messages, everyone "
        "replies in threads.",
    )
    welcome: str = Field(
        default="", description="Shown once to each person who joins the channel; empty for none."
    )
    participant_ids: list[uuid.UUID] | None = Field(
        description="Direct and group conversations: the people it is between."
    )
    participants: list[ConversationParticipantOut] | None = Field(
        default=None,
        description="Only for a direct or group conversation listed outside its own workspace: "
        "the names of the people in it, which that workspace may not know.",
    )
    created_by_id: uuid.UUID | None
    created_at: datetime
    archived_at: datetime | None
    last_seq: int = Field(description="`seq` of the newest message.")
    last_message_at: datetime | None
    membership: MembershipOut | None = Field(
        default=None,
        description="Null when the caller is not a member, and in realtime events.",
    )
    can_manage: bool | None = Field(
        default=None, description="Whether the caller can manage the channel. Null in events."
    )


class ChannelCreate(BaseModel):
    name: ChannelName
    is_private: bool = False
    level_rank: int | None = Field(
        default=None, ge=0, description="Defaults to the default level of the project."
    )
    topic: Topic = ""
    description: Description = ""
    exclude_from_memory: bool = False
    show_in_all_workspaces: bool = Field(
        default=False,
        description="Its members also find it in the list of every other workspace they open.",
    )


class DirectOpen(BaseModel):
    user_ids: list[uuid.UUID] = Field(
        max_length=8,
        description="The other people. One opens the direct conversation with that person, "
        "several a group conversation, none the caller's own notes.",
    )


class ConversationUpdate(BaseModel):
    name: ChannelName | None = None
    topic: Topic | None = None
    description: Description | None = None
    exclude_from_memory: bool | None = None
    show_in_all_workspaces: bool | None = None
    managers_post: bool | None = None
    welcome: Welcome | None = None
    level_rank: int | None = Field(default=None, ge=0)
    is_private: bool | None = None
    confirm_widening: bool = Field(
        default=False,
        description="Required to lower the level or to make a private channel public: "
        "both let more people read the history (see the audience preview).",
    )


class ConversationAudiencePreview(BaseModel):
    """Who could read a channel with another level or visibility, before changing it."""

    current_readers: int
    new_readers: int
    gained_readers: int = Field(description="People who would start reading the channel.")
    lost_readers: int = Field(description="People who would stop reading the channel.")
    messages: int = Field(description="Messages of the history they would gain or lose.")
    widening: bool = Field(description="True when the change needs `confirm_widening`.")


class ConversationMemberOut(BaseModel):
    user_id: uuid.UUID
    is_manager: bool
    joined_at: datetime


class ReadersCheck(BaseModel):
    user_ids: list[uuid.UUID] = Field(
        min_length=1, max_length=100, description="The people about to be mentioned."
    )


class ReaderOut(BaseModel):
    user_id: uuid.UUID
    can_read: bool


class ReadersOut(BaseModel):
    people: list[ReaderOut] = Field(
        description="Each member of the workspace asked about, once, in the order asked. "
        "Anyone else is left out."
    )


class MemberAdd(BaseModel):
    is_manager: bool = Field(
        default=False, description="Channels only: a group conversation has no managers."
    )
    confirm_widening: bool = Field(
        default=False,
        description="Group conversations: confirm that the person reads everything already said "
        "in it. Without it the answer is 409 `conversation.confirmation_required` with the "
        "number of `messages` they would read.",
    )


class PreferencesUpdate(BaseModel):
    notify: NotifyLevel | None = Field(
        default=None,
        description="Defaults: `all` in direct conversations, `mentions` in channels.",
    )
    muted: bool | None = Field(default=None, description="Mute for ever, or stop muting.")
    muted_until: AwareDatetime | None = Field(
        default=None, description="Mute until this time. Send null with `muted: false` to stop."
    )
    welcome_seen: Literal[True] | None = Field(
        default=None, description="Close the welcome of the channel."
    )


# --- Messages ---------------------------------------------------------------

MessageBody = Annotated[str, StringConstraints(max_length=40_000)]
Emoji = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^\S+$")]


class MentionOut(BaseModel):
    """Something the body refers to. Ids only: names and titles are resolved by whoever
    renders the message, with their own access."""

    type: Literal[
        "user",
        "invited",
        "group",
        "everyone",
        "here",
        "syna",
        "channel",
        "page",
        "whiteboard",
        "memory",
    ] = Field(
        description="`syna` mentions the built-in assistant, which answers in the thread. "
        "`invited` is a person who has not joined yet, by the id of the invitation: it becomes "
        "`user` when they do."
    )
    id: uuid.UUID | None = None


class CallOut(BaseModel):
    """A call started in the conversation: the link of the service it happens in."""

    url: str = Field(description="An https link, opened as it is and never as markup.")
    host: str = Field(description="Where the link leads, to show next to it (`meet.jit.si`).")


class ForwardedOut(BaseModel):
    """The message a forwarded message quotes, as it was when it was forwarded."""

    message_id: uuid.UUID | None = Field(
        description="The original: open it only if the caller can read it (404 otherwise)."
    )
    author_id: uuid.UUID | None
    author_name: str
    body: str | None = Field(
        description="Plain text with names written out. Null once the original is deleted."
    )
    created_at: datetime
    files: int = Field(description="How many files stayed with the original.")


class SystemEventOut(BaseModel):
    """What happened to the conversation, as data to translate. It carries no text: names
    of channels are never kept in a history."""

    event: Literal[
        "member.joined",
        "member.left",
        "member.added",
        "member.removed",
        "conversation.renamed",
        "conversation.level_changed",
        "conversation.visibility_changed",
        "conversation.retention_changed",
    ]
    actor_id: uuid.UUID | None = Field(
        description="Who did it: the person who joined or left, who added or removed someone, "
        "who changed the channel."
    )
    user_id: uuid.UUID | None = Field(
        description="The person who joined, left, was added or removed."
    )
    from_: str | int | None = Field(
        alias="from",
        description="The level rank, `public` or `private`, or the days messages are kept (null: "
        "forever), before the change.",
    )
    to: str | int | None = Field(description="The same, after it.")

    model_config = ConfigDict(populate_by_name=True)


class IntegrationOut(BaseModel):
    """What an integration message shows as its author."""

    name: str
    icon: str = Field(description="An emoji, or the `:name:` of a custom one; may be empty.")


class LinkPreviewOut(BaseModel):
    """What an external page says about itself, as plain text. No image."""

    url: str
    title: str | None
    description: str | None
    site_name: str | None


class ReactionOut(BaseModel):
    emoji: str
    count: int = Field(description="Of the people in `user_ids` and in `names`.")
    user_ids: list[uuid.UUID]
    names: list[str] = Field(
        default=[],
        description="On a message brought in from Slack: who reacted there and is not a member.",
    )
    custom_emoji_id: uuid.UUID | None = Field(
        default=None,
        description="The custom emoji `:name:` stands for; null for a Unicode emoji, or once "
        "the custom emoji was removed (show the name as text).",
    )


class MessageAttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    file_name: str
    content_type: str
    size_bytes: int
    transcript: str | None = Field(
        default=None, description="What is said in a recording, once it is written out."
    )
    transcript_state: TranscriptState | None = Field(
        default=None,
        description="Whether a recording is being written out. Null: nothing writes it out.",
    )


PollOption = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
PollQuestion = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]


def _no_repeated_option(options: list[str]) -> list[str]:
    if len({option.casefold() for option in options}) < len(options):
        raise ValueError("Two options are the same")
    return options


PollOptions = Annotated[
    list[PollOption], Field(min_length=2, max_length=10), AfterValidator(_no_repeated_option)
]


class PollCreate(BaseModel):
    question: PollQuestion
    options: PollOptions
    multiple: bool = Field(default=False, description="Each person may choose several options.")
    thread_root_id: uuid.UUID | None = None


class PollVote(BaseModel):
    options: list[int] = Field(
        max_length=10,
        description="The positions of every option the caller chooses, from 0: they replace the "
        "earlier choice. Empty takes the vote back.",
    )


class PollOptionOut(BaseModel):
    text: str
    user_ids: list[uuid.UUID] = Field(description="Who chose it.")


class MessageButton(BaseModel):
    """A button of a bot's message."""

    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:-]{1,64}$")] = Field(
        description="What the bot receives when it is pressed."
    )
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    style: Literal["default", "primary", "danger"] = "default"


class ButtonChosen(BaseModel):
    id: str
    user_id: uuid.UUID
    at: datetime


class MessageButtonsOut(BaseModel):
    items: list[MessageButton]
    chosen: ButtonChosen | None = Field(
        description="The first press, which settles the message: no other is accepted."
    )


class ButtonPress(BaseModel):
    button_id: str = Field(max_length=64)


class PollOut(BaseModel):
    options: list[PollOptionOut]
    multiple: bool
    closed_at: datetime | None


class ConversationFileOut(BaseModel):
    """A file posted in a conversation, with the message that carries it."""

    file: MessageAttachmentOut
    message_id: uuid.UUID
    thread_root_id: uuid.UUID | None
    author_id: uuid.UUID | None
    created_at: datetime


class ConversationFilePage(BaseModel):
    items: list[ConversationFileOut] = Field(description="Newest first.")
    has_more: bool


class MessageOut(BaseModel):
    id: uuid.UUID
    from_global: bool = False
    conversation_id: uuid.UUID
    seq: int = Field(description="Position in the conversation: the cursor of the history.")
    author_id: uuid.UUID | None
    author_kind: AuthorKind = Field(
        description="Who wrote it: a `person`, a `bot` of the workspace (`author_id` is its "
        "account), an `integration` (an incoming webhook or a connection, see `integration`) "
        "the built-in `assistant`, or the conversation itself (`system`, see `system`). Show "
        "every kind but `person` with its own label: text from bots and integrations is "
        "untrusted input."
    )
    integration: IntegrationOut | None = Field(
        description="Set when `author_kind` is `integration`: the name and icon to show."
    )
    imported_from: Literal["slack"] | None = Field(
        default=None,
        description="Set on a message an admin brought in from another product: say so next to "
        "its author. Of an `integration`, `integration.name` is a person who is not a member.",
    )
    system: SystemEventOut | None = Field(
        default=None,
        description="Set when `author_kind` is `system`: what happened, for the client to "
        "translate. Such a message has no text, no author, no thread and no reactions that "
        "matter; it never notifies anyone and does not count as unread.",
    )
    call: CallOut | None = Field(
        default=None,
        description="Set on a call message (`body` is then the fixed text `started a call`): "
        "the link to open in a new tab and its host. Null once the message is deleted.",
    )
    forwarded: ForwardedOut | None = Field(
        default=None, description="Set on a forwarded message: what it quotes."
    )
    poll: PollOut | None = Field(default=None, description="Set on a poll: `body` is its question.")
    buttons: MessageButtonsOut | None = Field(
        default=None, description="Set on a message of a bot that asks for an answer."
    )
    row_ids: list[uuid.UUID] = Field(
        default=[], description="The database rows made from this message."
    )
    body: str | None = Field(
        description="Markdown. References are written `[[user:<id>]]`, `[[everyone]]`, "
        "`[[here]]`, `[[syna]]`, `[[channel:<id>]]`, `[[page:<id>]]` and `[[memory:<id>]]`. "
        "Null once "
        "the message is deleted."
    )
    mentions: list[MentionOut]
    withheld: bool = Field(
        default=False,
        description="An answer of the assistant written from something the caller cannot "
        "read now: `body` is empty and it has no references; show it with "
        "`withheld_reason`.",
    )
    withheld_reason: str | None = Field(
        default=None,
        description="Why the answer is withheld, for the client to translate: "
        "`sources_unavailable`.",
    )
    thread_root_id: uuid.UUID | None = Field(description="Set on a reply.")
    broadcast: bool = Field(description="A reply also sent to the conversation.")
    reply_count: int
    reply_user_ids: list[uuid.UUID] = Field(description="Who replied in the thread.")
    last_reply_at: datetime | None
    reactions: list[ReactionOut]
    attachments: list[MessageAttachmentOut]
    link_previews: list[LinkPreviewOut] = Field(
        description="Previews of up to three external links, filled in a few seconds after "
        "posting or editing (`message.updated`). Links to Syna itself are in `mentions`."
    )
    created_at: datetime
    edited_at: datetime | None
    deleted_at: datetime | None = Field(
        description="A deleted message is a placeholder kept where a thread hangs from it."
    )
    pinned_at: datetime | None
    pinned_by_id: uuid.UUID | None


class MessageCreate(BaseModel):
    body: MessageBody = ""
    attempt_id: uuid.UUID | None = Field(
        default=None,
        description="An identifier the client makes for this message. Sent again with the same "
        "one, as when the answer was lost, nothing is posted: the answer is the first message. "
        "With other content, or in another conversation, it is refused.",
    )
    thread_root_id: uuid.UUID | None = Field(
        default=None, description="Reply in the thread of this message."
    )
    broadcast: bool = Field(default=False, description="Also send the reply to the conversation.")
    attachment_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=10,
        description="Files the caller uploaded to this conversation and has not posted yet.",
    )
    buttons: list[MessageButton] = Field(
        default_factory=list,
        max_length=5,
        description="Only for bots: buttons under the message. The first person to press one "
        "answers for everyone and the bot receives `button.pressed`.",
    )


class MessageForward(BaseModel):
    conversation_id: uuid.UUID = Field(description="Where to forward it.")
    body: MessageBody = Field(default="", description="What the caller adds above the quote.")


class MessageRowCreate(BaseModel):
    database_id: uuid.UUID
    title: str = Field(default="", max_length=255)
    values: dict[str, Any] = Field(default={}, description="Keyed by property id or name.")
    template_id: uuid.UUID | None = None


class MessageUpdate(BaseModel):
    body: MessageBody


class MessagePage(BaseModel):
    items: list[MessageOut] = Field(description="Oldest first.")
    has_older: bool
    has_newer: bool


class ThreadOut(BaseModel):
    root: MessageOut
    replies: list[MessageOut] = Field(description="Oldest first.")
    has_older: bool
    has_newer: bool
    following: bool = Field(description="Whether the caller is notified of new replies.")


class ThreadSummaryOut(BaseModel):
    conversation_id: uuid.UUID
    root: MessageOut
    reply_count: int
    last_reply_at: datetime | None
    last_reply: MessageOut | None = Field(description="The newest reply that was not deleted.")
    following: bool = Field(
        description="Whether the caller is notified of new replies: false for a thread they "
        "wrote or replied in without following it explicitly (see `PUT /messages/{id}/follow`)."
    )
    unread_count: int = Field(
        description="The caller's unread notifications about replies in the thread: they stop "
        "when it is marked as read (`POST /notifications/read` with `thread_id`)."
    )


class ThreadSummaryPage(BaseModel):
    items: list[ThreadSummaryOut] = Field(description="Latest activity first.")
    next_cursor: uuid.UUID | None = Field(
        description="Pass it as `cursor` for the next page; null on the last one."
    )


class RevisionOut(BaseModel):
    body: str
    written_at: datetime


class SavedMessageOut(BaseModel):
    message: MessageOut
    saved_at: datetime


class ReferencesLookup(BaseModel):
    message_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=100,
        description="The messages shown on a page; the ones the caller cannot read are ignored.",
    )


ReferenceKind = Literal["user", "channel", "page", "whiteboard", "memory"]


class ReferenceOut(BaseModel):
    """Something a message refers to, as the caller may see it. Only an `available`
    reference has more than its type, id and state."""

    type: ReferenceKind
    id: uuid.UUID
    state: ReferenceState = Field(
        description="`restricted`: out of the caller's reach (or not there at all); "
        "`removed`: a page or item in the trash, or a person who left the workspace."
    )
    title: str | None = Field(
        default=None, description="The name of a person or channel, the title of a page or item."
    )
    kind: str | None = Field(
        default=None,
        description="`channel`, `whiteboard`, the kind of the page (`database` for a "
        "database) or of the memory item.",
    )
    level_rank: int | None = None
    project_id: uuid.UUID | None = None
    page_id: uuid.UUID | None = Field(
        default=None, description="For a memory item that mirrors a page: the page to open."
    )
    whiteboard_id: uuid.UUID | None = Field(
        default=None,
        description="For a memory item that mirrors a whiteboard: the whiteboard to open "
        "(`page_id` is then null).",
    )


class ReferencesOut(BaseModel):
    references: list[ReferenceOut] = Field(
        description="Each reference once, in the order of the messages and of the text."
    )


# --- Read state and notifications -------------------------------------------


class ReadPosition(BaseModel):
    message_id: uuid.UUID | None = Field(
        default=None,
        description="Mark as read up to this message; the newest one when omitted.",
    )


class UnreadFrom(BaseModel):
    message_id: uuid.UUID = Field(description="This message and the later ones become unread.")


class ReadStateOut(BaseModel):
    conversation_id: uuid.UUID
    last_read_seq: int
    unread_count: int
    mention_count: int


class NotificationOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: NotificationKind
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    actor_id: uuid.UUID | None
    created_at: datetime
    read_at: datetime | None
    message: MessageOut | None = Field(
        default=None, description="The message it is about. Left out of realtime events."
    )


class NotificationPage(BaseModel):
    items: list[NotificationOut] = Field(description="Newest first.")
    has_more: bool
    unread_count: int = Field(description="Unread notifications the caller can still open.")


# --- Presence ---------------------------------------------------------------


class StatusOut(BaseModel):
    text: str
    emoji: str
    expires_at: datetime | None


class StatusUpdate(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    emoji: Annotated[str, StringConstraints(max_length=16, pattern=r"^[^\sA-Za-z:]*$")] = Field(
        default="",
        description="One standard emoji; the custom emoji of a workspace cannot be used.",
    )
    expires_at: AwareDatetime | None = Field(
        default=None, description="When the status clears itself. Null: until cleared."
    )


class AwayUpdate(BaseModel):
    away: bool = Field(description="Shown as away while connected, until set back to false.")


class MyStatus(BaseModel):
    """What the caller shows the people who see them."""

    status: StatusOut | None
    away: bool = Field(description="Set as away by hand.")
    notifications_paused_until: datetime | None = Field(
        description="Notifications paused until then (``PATCH /notifications/settings``)."
    )


class PresenceOut(BaseModel):
    user_id: uuid.UUID
    presence: Presence
    status: StatusOut | None
    notifications_paused_until: datetime | None = Field(
        description="While set, the person receives no push and no e-mail right away."
    )
    time_zone: str | None = Field(
        default=None, description="Where the person's device says they are (IANA name)."
    )


class TypingIn(BaseModel):
    thread_root_id: uuid.UUID | None = None


# --- Search -----------------------------------------------------------------


class MessageSearchPage(BaseModel):
    items: list[MessageOut] = Field(description="Newest first.")
    has_more: bool


class CommonWorkspace(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: Role


class GlobalConversationRow(BaseModel):
    conversation: ConversationOut
    source_ids: list[uuid.UUID]
    workspace_name: str
    project_name: str | None
    common_workspace_count: int
    activity_at: datetime
    unread_count: int
    favourite: bool
    preview: str | None = Field(description="The last message as one line of plain text.")
    preview_kind: Literal["text", "files", "call", "forward"] | None = Field(
        description="What the last message is when it has no text of its own."
    )
    preview_author_id: uuid.UUID | None
    preview_author: str | None = Field(description="The name of who wrote the last message.")


class GlobalConversationPage(BaseModel):
    items: list[GlobalConversationRow]
    next_cursor: str | None
    unread_direct: int
    unread_channel: int
    unread_total: int


class GlobalConversation(BaseModel):
    conversation_id: uuid.UUID
    workspace_id: uuid.UUID
    workspace_name: str
    unread_count: int
    last_read_seq: int | None
    last_seq: int
    message_count: int = 0


class MessageAt(BaseModel):
    message_id: uuid.UUID | None


class GlobalThread(BaseModel):
    id: uuid.UUID
    draft_identity: str
    draft_participant_sets: list[list[uuid.UUID]]
    draft_aliases: list[str]
    target: ConversationOut
    sources: list[GlobalConversation]
    project_name: str | None
    group_workspaces: list[str]
    pinned_count: int = 0
    scheduled_count: int = 0
    participants: list[ConversationParticipantOut]
    writable: bool
    needs_destination: bool
    muted_in: str | None
    notify: NotifyLevel | None


class GlobalDirectOpen(DirectOpen):
    current_workspace_id: uuid.UUID | None = None
    require_current_workspace: bool = False


class GlobalMessageCreate(MessageCreate):
    attachment_conversation_id: uuid.UUID | None = Field(
        default=None, description="Conversation in which these files were uploaded."
    )


class GlobalMessagePage(MessagePage):
    positions: dict[uuid.UUID, int] = Field(
        description="Per-conversation read ceilings of the loaded history."
    )


class GlobalReadPosition(BaseModel):
    positions: dict[uuid.UUID, Annotated[int, Field(ge=0)]] = Field(default_factory=dict)
