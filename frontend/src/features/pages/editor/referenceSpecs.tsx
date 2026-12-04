import { createReactInlineContentSpec } from '@blocknote/react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useMembers } from '@/features/people/api'
import { MemoryCitationView, PageMentionView, WhiteboardMentionView } from './ReferenceChips'
import { useReferences } from './references'

function Atom({ children, marks }: { children: ReactNode; marks?: unknown }) {
  const styles = new Set(Array.isArray(marks) ? marks.map((mark) => mark?.type) : [])
  if (styles.has('bold')) children = <strong className="[&_span]:font-bold">{children}</strong>
  if (styles.has('italic')) children = <em>{children}</em>
  if (styles.has('strike')) children = <s className="[&_span]:line-through">{children}</s>
  if (styles.has('code')) children = <code>{children}</code>
  return <span className="syna-reference">{children}</span>
}

export const memoryCitation = createReactInlineContentSpec(
  {
    type: 'memoryCitation',
    propSchema: { itemId: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent, node }) => (
      <Atom marks={node.attrs.marks}>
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
    render: ({ inlineContent, node, editor, getPos }) => {
      const { pageId } = inlineContent.props
      const compact = node.attrs.compact === true
      const toggleCompact = () => {
        const pos = getPos()
        if (pos === undefined || !editor.isEditable) return
        editor.transact((tr) => tr.setNodeAttribute(pos, 'compact', !compact))
      }
      return (
        <Atom marks={node.attrs.marks}>
          <PageMentionView
            pageId={pageId}
            compact={compact}
            onToggleCompact={editor.isEditable ? toggleCompact : undefined}
          />
        </Atom>
      )
    },
  },
)

// y-prosemirror syncs XML element attributes on atoms. The mark array belongs
// on the node itself because BlockNote's public prop schema accepts only scalars.
for (const { implementation } of [memoryCitation, pageMention]) {
  implementation.node = implementation.node.extend({
    addAttributes() {
      return { ...this.parent?.(), marks: { default: null, rendered: false } }
    },
  })
}
// A page link may cut a long title short instead of letting it wrap with the text. Kept on
// the node like the marks, so that inserting a link anywhere need not name it.
pageMention.implementation.node = pageMention.implementation.node.extend({
  addAttributes() {
    return { ...this.parent?.(), compact: { default: false, rendered: false } }
  },
})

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
