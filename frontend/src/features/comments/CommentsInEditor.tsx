import { useBlockNoteEditor, useComponentsContext, useEditorState } from '@blocknote/react'
import { MessageSquarePlus, PencilLine } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { modKeyLabel } from '@/components/ui/Kbd'
import {
  ANCHOR_ATTRIBUTE,
  COMMENT_EVENT,
  cursorTouches,
  selectedCommentBlock,
  selectedPassage,
  threadsAtCursor,
  topLevelBlockAtCursor,
} from './anchor'
import { useComments } from './CommentsContext'
import type { AnyEditor } from './CommentsContext'
import { ReaderSuggestButton } from './Suggestion'

/**
 * The comment shortcut and clicks on highlighted passages, inside the page editor.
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
  const blockAnchors = comments?.blockAnchors
  useEffect(() => {
    if (!activate) return
    return editor.onSelectionChange(() => {
      if (!editor.prosemirrorView?.hasFocus()) return
      const block = selectedCommentBlock(editor)
      // The active thread is not left while the cursor is still against its passage.
      if (!block && activeId && cursorTouches(editor, activeId)) return
      const here = block
        ? Array.from(blockAnchors ?? [])
            .filter(([, id]) => id === block)
            .map(([id]) => id)
        : threadsAtCursor(editor)
      if (here.length && (block || editor.prosemirrorState.selection.empty)) {
        if (!activeId || !here.includes(activeId)) activate(here[0]!)
      } else if (activeId && activeId !== draftId && !here.includes(activeId)) {
        activate(null)
      }
    })
  }, [editor, activate, activeId, draftId, blockAnchors])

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

  return <ReaderSuggestButton editor={editor} />
}

/** Suggests an edit of the block the cursor is in, rather than making it. */
export function SuggestButton() {
  const { t } = useTranslation('comments')
  const Components = useComponentsContext()!
  const comments = useComments()
  const editor = useBlockNoteEditor()
  if (!comments?.canAnchor) return null
  return (
    <Components.FormattingToolbar.Button
      className="bn-button"
      label={t('suggestion.action')}
      mainTooltip={t('suggestion.action')}
      icon={<PencilLine aria-hidden />}
      onClick={() => {
        const blockId = topLevelBlockAtCursor(editor as unknown as AnyEditor)
        if (blockId) comments.suggest(blockId)
      }}
    />
  )
}

export function CommentButton() {
  const { t } = useTranslation('comments')
  const Components = useComponentsContext()!
  const comments = useComments()
  const editor = useBlockNoteEditor()
  const canComment = useEditorState({
    editor,
    selector: ({ editor }) => Boolean(selectedCommentBlock(editor) || selectedPassage(editor)),
  })
  if (!comments?.canAnchor || !canComment) return null
  return (
    <Components.FormattingToolbar.Button
      className="bn-button"
      label={t('add')}
      mainTooltip={t('add')}
      secondaryTooltip={`${modKeyLabel()}⇧M`}
      icon={<MessageSquarePlus aria-hidden />}
      onClick={() => comments.startDraft()}
    >
      {t('commentAction')}
    </Components.FormattingToolbar.Button>
  )
}
