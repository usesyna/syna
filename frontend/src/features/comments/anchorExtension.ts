import { createExtension } from '@blocknote/core'
import { CommentMark } from '@blocknote/core/comments'
import { ANCHOR_ATTRIBUTE, ANCHOR_MARK, COMMENT_EVENT } from './anchor'

const CommentAnchorMark = CommentMark.extend({
  name: ANCHOR_MARK,
  // Typing right after a passage does not stretch it.
  inclusive: false,
  addAttributes() {
    return {
      threadId: {
        default: '',
        renderHTML: (attributes: { threadId?: string }) => ({
          [ANCHOR_ATTRIBUTE]: attributes.threadId ?? '',
        }),
        parseHTML: () => '',
      },
    }
  },
  renderHTML({ HTMLAttributes }: { HTMLAttributes: Record<string, unknown> }) {
    return ['span', { ...HTMLAttributes, class: 'syna-comment-anchor' }, 0]
  },
  // Pasted text never brings a thread along: the passage stays where it was commented.
  parseHTML() {
    return []
  },
  extendMarkSchema(extension: { name: string }) {
    return extension.name === ANCHOR_MARK ? { blocknoteIgnore: true } : {}
  },
  addKeyboardShortcuts() {
    const ask = () => {
      this.editor.view.dom.dispatchEvent(new CustomEvent(COMMENT_EVENT, { bubbles: true }))
      return true
    }
    return { 'Mod-Alt-m': ask, 'Mod-Shift-m': ask }
  },
})

/** Registers the anchor mark with an editor: `extensions: [commentAnchors]`. */
export const commentAnchors = createExtension({
  key: 'commentAnchors',
  tiptapExtensions: [CommentAnchorMark],
})
