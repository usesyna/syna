import { BlockNoteSchema, defaultBlockSpecs, defaultInlineContentSpecs } from '@blocknote/core'
import { createReactInlineContentSpec } from '@blocknote/react'
import { useTranslation } from 'react-i18next'
import {
  memoryCitation,
  pageMention,
  whiteboardMention,
} from '@/features/pages/editor/referenceSpecs'
import { InvitedMention } from '@/features/people/invited'
import { useConversation } from '../api'
import { GroupMention, Mention, useMentioned } from '../message/MessageBody'

function UserChip({ userId }: { userId: string }) {
  const { t } = useTranslation('conversations')
  const { name, invited } = useMentioned(userId)
  if (invited) return <InvitedMention person={invited} />
  return <Mention>@{name ?? t('people.someone')}</Mention>
}

function ChannelChip({ conversationId }: { conversationId: string }) {
  const { t } = useTranslation('conversations')
  const name = useConversation(conversationId).data?.name
  return <Mention>#{name ?? t('references.privateChannel')}</Mention>
}

// Chips are atoms inside the text: the composer keeps only the id.
export const userMention = createReactInlineContentSpec(
  { type: 'userMention', propSchema: { userId: { default: '' } }, content: 'none' },
  {
    render: ({ inlineContent }) => (
      <span className="syna-reference">
        <UserChip userId={inlineContent.props.userId} />
      </span>
    ),
  },
)

export const groupMention = createReactInlineContentSpec(
  { type: 'groupMention', propSchema: { groupId: { default: '' } }, content: 'none' },
  {
    render: ({ inlineContent }) => (
      <span className="syna-reference">
        <GroupMention groupId={inlineContent.props.groupId} />
      </span>
    ),
  },
)

export const channelMention = createReactInlineContentSpec(
  { type: 'channelMention', propSchema: { conversationId: { default: '' } }, content: 'none' },
  {
    render: ({ inlineContent }) => (
      <span className="syna-reference">
        <ChannelChip conversationId={inlineContent.props.conversationId} />
      </span>
    ),
  },
)

export const broadcastMention = createReactInlineContentSpec(
  {
    type: 'broadcastMention',
    propSchema: { kind: { default: 'here', values: ['everyone', 'here'] as const } },
    content: 'none',
  },
  {
    render: ({ inlineContent }) => (
      <span className="syna-reference">
        <Mention>@{inlineContent.props.kind}</Mention>
      </span>
    ),
  },
)

// Asks Syna: the server answers this node, never the same words typed as text.
export const synaMention = createReactInlineContentSpec(
  { type: 'synaMention', propSchema: {}, content: 'none' },
  {
    render: () => (
      <span className="syna-reference">
        <Mention>@Syna</Mention>
      </span>
    ),
  },
)

const { paragraph, quote, bulletListItem, numberedListItem, codeBlock } = defaultBlockSpecs

/*
 * What a message can hold: the text blocks of a page that read well in a
 * conversation, and the same references as pages (people and channels too).
 * The Markdown written from it is composer/markdown.ts.
 */
export const messageSchema = BlockNoteSchema.create({
  blockSpecs: { paragraph, quote, bulletListItem, numberedListItem, codeBlock },
  inlineContentSpecs: {
    ...defaultInlineContentSpecs,
    userMention,
    groupMention,
    channelMention,
    broadcastMention,
    synaMention,
    pageMention,
    whiteboardMention,
    memoryCitation,
  },
})

export type MessageEditor = typeof messageSchema.BlockNoteEditor
