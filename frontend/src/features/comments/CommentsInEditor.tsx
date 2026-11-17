import {
  FormattingToolbar,
  FormattingToolbarController,
  getFormattingToolbarItems,
  useBlockNoteEditor,
  useComponentsContext,
} from '@blocknote/react'
import { MessageSquarePlus } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { modKeyLabel } from '@/components/ui/Kbd'
import { ANCHOR_ATTRIBUTE, COMMENT_EVENT, threadsAtCursor } from './anchor'
import { useComments } from './CommentsContext'
import type { AnyEditor } from './CommentsContext'

/**
 * The comments inside the page editor: the comment button of the selection
 * toolbar, the shortcut, and clicks on highlighted passages. Rendered inside
 * the editor view; it does nothing on a page without comments.
 */
export function CommentsInEditor() {
  const editor = useBlockNoteEditor() as unknown as AnyEditor
  const comments = useComments()
  const registerEditor = comments?.registerEditor
  const textChanged = comments?.textChanged

  useEffect(() => {
    if (!registerEditor) return
    registerEditor(editor)
    return () => registerEditor(null)
  }, [editor, registerEditor])

  useEffect(() => {
    if (!textChanged) return
    textChanged()
    let frame = 0
    const later = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(textChanged)
    }
    const stop = editor.onChange(later)
    return () => {
      cancelAnimationFrame(frame)
      stop?.()
    }
  }, [editor, textChanged])

  // The cursor resting in a passage makes its thread the active one.
  const activate = comments?.activate
  const activeId = comments?.activeId ?? null
  const draftId = comments?.draft?.id ?? null
  useEffect(() => {
    if (!activate) return
    return editor.onSelectionChange(() => {
      if (!editor.prosemirrorView?.hasFocus()) return
      const here = threadsAtCursor(editor)
      if (here.length && editor.prosemirrorState.selection.empty) {
        if (!activeId || !here.includes(activeId)) activate(here[0]!)
      } else if (activeId && activeId !== draftId && !here.includes(activeId)) {
        activate(null)
      }
    })
  }, [editor, activate, activeId, draftId])

  // A click on a highlighted passage opens its thread; the shortcut comments or opens.
  const startDraft = comments?.startDraft
  useEffect(() => {
    const element = editor.domElement
    if (!element || !activate || !startDraft) return
    const onClick = (event: MouseEvent) => {
      const anchor = (event.target as HTMLElement).closest?.(`[${ANCHOR_ATTRIBUTE}]`)
      const id = anchor?.getAttribute(ANCHOR_ATTRIBUTE)
      if (!id) return
      const style = getComputedStyle(anchor!)
      // Only highlighted passages (open threads) answer a click.
      if (style.cursor !== 'pointer') return
      activate(id, { reveal: true })
    }
    const onShortcut = () => {
      if (startDraft()) return
      const here = threadsAtCursor(editor)
      if (here.length) activate(here[0]!, { reveal: true, reply: true })
    }
    element.addEventListener('click', onClick)
    element.addEventListener(COMMENT_EVENT, onShortcut)
    return () => {
      element.removeEventListener('click', onClick)
      element.removeEventListener(COMMENT_EVENT, onShortcut)
    }
  }, [editor, activate, startDraft])

  return (
    <FormattingToolbarController
      formattingToolbar={() =>
        ownBlockSelected(editor) ? null : (
          <FormattingToolbar>
            {getFormattingToolbarItems()}
            {comments?.canAnchor ? <CommentButton key="comment" /> : null}
          </FormattingToolbar>
        )
      }
    />
  )
}

/** Blocks of Syna's own (a living block, a database, a whiteboard): nothing in them to format. */
const OWN_BLOCKS = new Set(['livingBlock', 'databaseView', 'whiteboard'])

/**
 * Whether the selection is one of those blocks as a whole, as it is right after one is inserted:
 * the toolbar would offer only a comment with no text to anchor it to.
 */
function ownBlockSelected(editor: AnyEditor): boolean {
  const selection = editor.prosemirrorState.selection as { node?: { type: { name: string } } }
  return Boolean(selection.node && OWN_BLOCKS.has(selection.node.type.name))
}

function CommentButton() {
  const { t } = useTranslation('comments')
  const Components = useComponentsContext()!
  const comments = useComments()
  return (
    <Components.FormattingToolbar.Button
      className="bn-button"
      label={t('add')}
      mainTooltip={t('add')}
      secondaryTooltip={`${modKeyLabel()}⇧M`}
      icon={<MessageSquarePlus aria-hidden />}
      onClick={() => comments?.startDraft()}
    >
      {t('commentAction')}
    </Components.FormattingToolbar.Button>
  )
}
