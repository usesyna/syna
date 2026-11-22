import { createReactInlineContentSpec } from '@blocknote/react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useMembers } from '@/features/people/api'
import { MemoryCitationView, PageMentionView, WhiteboardMentionView } from './ReferenceChips'
import { useReferences } from './references'

// The chips are atoms inside the text: the editor keeps only the id.
function Atom({ children }: { children: ReactNode }) {
  return <span className="syna-reference">{children}</span>
}

export const memoryCitation = createReactInlineContentSpec(
  {
    type: 'memoryCitation',
    propSchema: { itemId: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent }) => (
      <Atom>
        <MemoryCitationView itemId={inlineContent.props.itemId} />
      </Atom>
    ),
  },
)

export const pageMention = createReactInlineContentSpec(
  {
    type: 'pageMention',
    propSchema: { pageId: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent }) => (
      <Atom>
        <PageMentionView pageId={inlineContent.props.pageId} />
      </Atom>
    ),
  },
)

export const whiteboardMention = createReactInlineContentSpec(
  {
    type: 'whiteboardMention',
    propSchema: { whiteboardId: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent }) => (
      <Atom>
        <WhiteboardMentionView whiteboardId={inlineContent.props.whiteboardId} />
      </Atom>
    ),
  },
)

export const userMention = createReactInlineContentSpec(
  { type: 'userMention', propSchema: { userId: { default: '' } }, content: 'none' },
  {
    render: function PersonMention({ inlineContent }) {
      const workspace = useReferences()?.workspace
      const members = useMembers(workspace?.id ?? '', Boolean(workspace))
      const { t } = useTranslation('pages')
      const person = members.data?.find((member) => member.user_id === inlineContent.props.userId)
      return <span className="text-secondary-text">@{person?.name ?? t('references.person')}</span>
    },
  },
)
