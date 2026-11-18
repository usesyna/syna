import { createExtension } from '@blocknote/core'
import type { BlockNoteEditor } from '@blocknote/core'
import { CommentMark } from '@blocknote/core/comments'

/*
 * The passage a comment thread is about, marked in the shared document of the
 * page (backend pages/document.py, "Comment anchors"): a mark named
 * `commentAnchor` holding `threadId`. It lives in the Yjs document, so it
 * follows the text as people edit and reaches every collaborator. Threads may
 * overlap: the mark does not exclude itself, and y-prosemirror stores each one
 * under its own key.
 *
 * The mark draws nothing on its own. The comments of the page decide which
 * anchors are highlighted (open threads only) through a stylesheet keyed on
 * `data-comment-thread`, so a resolved thread leaves the text as it was.
 */

export const ANCHOR_MARK = 'commentAnchor'
export const ANCHOR_ATTRIBUTE = 'data-comment-thread'
/** Sent by the editor when the comment shortcut is pressed. */
export const COMMENT_EVENT = 'syna:comment'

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

// --- Working with anchors in an editor -------------------------------------

// The editor of any schema: anchors do not depend on the blocks of the page.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyEditor = BlockNoteEditor<any, any, any>

export interface TextRange {
  from: number
  to: number
}

/** The selected text, as a range and as it reads; null when nothing is selected. */
export function selectedPassage(editor: AnyEditor): (TextRange & { quote: string }) | null {
  const { selection, doc } = editor.prosemirrorState
  if (selection.empty) return null
  const quote = doc.textBetween(selection.from, selection.to, ' ', ' ').trim()
  if (!quote) return null
  return { from: selection.from, to: selection.to, quote }
}

// Anchors follow their threads, which have their own Undo: the editor's undo never takes a
// highlight away from a thread or gives one back to a deleted thread.

/** Marks a passage as the anchor of a thread. */
export function addAnchor(editor: AnyEditor, range: TextRange, threadId: string): void {
  editor.transact((tr) => {
    tr.setMeta('addToHistory', false)
    const type = tr.doc.type.schema.marks[ANCHOR_MARK]
    if (!type) return
    tr.addMark(range.from, range.to, type.create({ threadId }))
  })
}

/** Removes the anchor of a thread wherever it is in the document. */
export function removeAnchor(editor: AnyEditor, threadId: string): void {
  editor.transact((tr) => {
    tr.setMeta('addToHistory', false)
    tr.doc.descendants((node, pos) => {
      for (const mark of node.marks) {
        if (mark.type.name === ANCHOR_MARK && mark.attrs.threadId === threadId) {
          tr.removeMark(pos, pos + node.nodeSize, mark)
        }
      }
    })
  })
}

/** The threads anchored where the cursor is, innermost (shortest passage) first. */
export function threadsAtCursor(editor: AnyEditor): string[] {
  const { $from } = editor.prosemirrorState.selection
  return $from
    .marks()
    .filter((mark) => mark.type.name === ANCHOR_MARK && mark.attrs.threadId)
    .map((mark) => mark.attrs.threadId as string)
}

/** Every anchored thread in document order, each with the first position of its passage. */
export function anchorsInOrder(editor: AnyEditor): Map<string, number> {
  const found = new Map<string, number>()
  editor.prosemirrorState.doc.descendants((node, pos) => {
    for (const mark of node.marks) {
      const id = mark.attrs.threadId as string | undefined
      if (mark.type.name === ANCHOR_MARK && id && !found.has(id)) found.set(id, pos)
    }
  })
  return found
}

/** Puts the cursor at the start of a thread's passage and scrolls it into view. */
export function focusAnchor(editor: AnyEditor, threadId: string): boolean {
  const position = anchorsInOrder(editor).get(threadId)
  if (position === undefined) return false
  editor.focus()
  editor._tiptapEditor.chain().setTextSelection(position).scrollIntoView().run()
  return true
}

/**
 * A stored snapshot with its anchors under the mark name the editor knows:
 * y-prosemirror keeps overlapping anchors under `commentAnchor--<hash>`.
 */
export function withPlainAnchors<T>(snapshot: T): T {
  if (Array.isArray(snapshot)) return snapshot.map(withPlainAnchors) as T
  if (!snapshot || typeof snapshot !== 'object') return snapshot
  const node = snapshot as Record<string, unknown>
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(node)) {
    if (key === 'marks' && Array.isArray(value)) {
      out.marks = value.map((mark: { type?: unknown }) =>
        typeof mark?.type === 'string' && mark.type.startsWith(`${ANCHOR_MARK}--`)
          ? { ...mark, type: ANCHOR_MARK }
          : mark,
      )
    } else {
      out[key] = withPlainAnchors(value)
    }
  }
  return out as T
}
