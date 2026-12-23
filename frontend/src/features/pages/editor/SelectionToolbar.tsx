import { isTouchDevice } from '@blocknote/core'
import { FormattingToolbarExtension } from '@blocknote/core/extensions'
import {
  FileCaptionButton,
  FileDownloadButton,
  FileRenameButton,
  FormattingToolbar,
  GenericPopover,
  MobileFormattingToolbarController,
  getFormattingToolbarItems,
  useBlockNoteEditor,
  useComponentsContext,
  useEditorDOMElement,
  useEditorState,
  useExtension,
  useVirtualKeyboard,
} from '@blocknote/react'
import { Eye, EyeOff } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CommentButton, SuggestButton } from '@/features/comments/CommentsInEditor'
import { SyncSelectionButton } from '@/features/syncedBlocks/SyncSelectionButton'
import {
  attachmentKind,
  fileAddress,
  isFileControl,
  toggleFilePreview,
  useFileAttachment,
} from './fileAttachment'
import type { PageEditor } from './schema'
import { WritingToolbarButton } from './WritingTools'

const OWN_BLOCKS = new Set(['livingBlock', 'databaseView', 'whiteboard', 'htmlPage', 'syncedBlock'])
const FILE_DETAILS = [FileCaptionButton, FileDownloadButton, FileRenameButton]

function Toolbar() {
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const components = useComponentsContext()!
  const { t } = useTranslation('pages')
  const file = useEditorState({
    editor,
    selector: ({ editor }) => {
      const blocks = editor.getSelection()?.blocks ?? [editor.getTextCursorPosition().block]
      const [block] = blocks
      return blocks.length === 1 && block?.type === 'file' ? block : undefined
    },
  })
  const address = fileAddress(file?.props.url ?? '')
  const attachment = useFileAttachment(address?.id)
  const readable =
    !file?.props.url || (address && (!address.id || (attachment.data && !attachment.isError)))
  const pdf = readable && attachment.data && attachmentKind(attachment.data) === 'pdf'
  const showPreview = file?.props.showFilePreview !== false
  const previewLabel = t(showPreview ? 'file.hidePreview' : 'file.showPreview')
  const selection = editor.prosemirrorState.selection as { node?: { type: { name: string } } }
  if (selection.node && OWN_BLOCKS.has(selection.node.type.name)) {
    return (
      <FormattingToolbar>
        <CommentButton />
      </FormattingToolbar>
    )
  }

  return (
    <FormattingToolbar>
      {getFormattingToolbarItems().filter(
        (item) => readable || !FILE_DETAILS.some((button) => button === item.type),
      )}
      {file && pdf && editor.isEditable && (
        <components.FormattingToolbar.Button
          className="bn-button"
          label={previewLabel}
          mainTooltip={previewLabel}
          icon={showPreview ? <EyeOff aria-hidden /> : <Eye aria-hidden />}
          isSelected={showPreview}
          onClick={() => toggleFilePreview(editor, file.id)}
        />
      )}
      <CommentButton key="comment" />
      <SuggestButton key="suggest" />
      <WritingToolbarButton key="writing" />
      <SyncSelectionButton key="sync" />
    </FormattingToolbar>
  )
}

export function SelectionToolbar() {
  const keyboardOpen = useVirtualKeyboard()
  return isTouchDevice() && keyboardOpen ? (
    <MobileFormattingToolbarController formattingToolbar={Toolbar} />
  ) : (
    <DesktopSelectionToolbar />
  )
}

/** Snapshot the local selection, relative to the editor so it can still follow scrolling. */
function selectionAnchor(editor: PageEditor) {
  const view = editor.prosemirrorView!
  const { from, to } = view.state.selection
  const start = view.domAtPos(from)
  const end = view.domAtPos(to)
  const range = view.dom.ownerDocument.createRange()
  range.setStart(start.node, start.offset)
  range.setEnd(end.node, end.offset)
  const selection = range.getBoundingClientRect()
  const origin = view.dom.getBoundingClientRect()

  const startElement = start.node instanceof Element ? start.node : start.node.parentElement
  const block = startElement?.closest('.bn-block-outer')
  const previous =
    block?.previousElementSibling ??
    block?.parentElement
      ?.closest('.bn-block-outer')
      ?.querySelector(':scope > .bn-block > .bn-block-content')
  const previousText = Array.from(previous?.querySelectorAll('.bn-inline-content') ?? []).flatMap(
    (line) => {
      range.selectNodeContents(line)
      return Array.from(range.getClientRects())
    },
  )
  const firstBlock = editor.getSelection()?.blocks[0] ?? editor.getTextCursorPosition().block
  const alignment = 'textAlignment' in firstBlock.props ? firstBlock.props.textAlignment : 'left'

  return {
    editor,
    selection,
    previousText,
    placement: alignment === 'right' ? 'top-end' : alignment === 'center' ? 'top' : 'top-start',
    reference: {
      element: view.dom.firstElementChild ?? view.dom,
      getBoundingClientRect: () => {
        const current = view.dom.getBoundingClientRect()
        return new DOMRect(
          selection.x + current.x - origin.x,
          selection.y + current.y - origin.y,
          selection.width,
          selection.height,
        )
      },
    },
  } as const
}

function DesktopSelectionToolbar() {
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const element = useEditorDOMElement()
  const { store } = useExtension(FormattingToolbarExtension, { editor })
  const [snapshot, setSnapshot] = useState<ReturnType<typeof selectionAnchor> | null>(null)
  const anchor = snapshot?.editor === editor ? snapshot : null

  useEffect(() => {
    if (!element) return
    const root = element.ownerDocument
    let pointer: number | undefined
    let frame = 0
    const close = () => {
      cancelAnimationFrame(frame)
      setSnapshot(null)
    }
    const capture = () => {
      cancelAnimationFrame(frame)
      if (pointer !== undefined) return
      // Wait for the browser's final selection and BlockNote's eligibility check on release.
      frame = requestAnimationFrame(() => {
        setSnapshot(store.state && editor.isFocused() ? selectionAnchor(editor) : null)
      })
    }
    const onDown = (event: PointerEvent) => {
      if (!event.isPrimary || event.button !== 0) return
      if (isFileControl(event.target)) return
      pointer = event.pointerId
      close()
    }
    const onUp = (event: PointerEvent) => {
      if (pointer !== event.pointerId) return
      pointer = undefined
      capture()
    }
    const onCancel = (event: PointerEvent) => {
      if (pointer === event.pointerId) pointer = undefined
    }
    element.addEventListener('pointerdown', onDown)
    root.addEventListener('pointerup', onUp, true)
    root.addEventListener('pointercancel', onCancel, true)
    const stopSelection = editor.onSelectionChange(capture, false)
    const stopChange = editor.onChange(() => {
      if (editor.prosemirrorState.selection.empty) close()
    })
    const stopFocus = editor.onFocusChange(
      (_, { focused }) => {
        if (focused) capture()
        else close()
      },
      { includeEditorUI: true },
    )
    return () => {
      cancelAnimationFrame(frame)
      element.removeEventListener('pointerdown', onDown)
      root.removeEventListener('pointerup', onUp, true)
      root.removeEventListener('pointercancel', onCancel, true)
      stopSelection()
      stopChange()
      stopFocus()
    }
  }, [editor, element, store])

  if (!anchor) return null

  return (
    <GenericPopover
      reference={anchor.reference}
      focusManagerProps={{ disabled: true }}
      elementProps={{
        style: { zIndex: 40 },
        onMouseDownCapture: (event) => {
          if ((event.target as Element).closest('button')) event.preventDefault()
        },
      }}
      useFloatingOptions={{
        open: true,
        strategy: 'fixed',
        placement: anchor.placement,
        onOpenChange: (open, _, reason) => {
          if (open) return
          setSnapshot(null)
          if (reason === 'escape-key') editor.focus()
        },
        middleware: [
          {
            name: 'selectionPlacement',
            fn: ({ x, rects, elements }) => {
              const { reference, floating } = rects
              const viewport = elements.floating.ownerDocument.documentElement
              const gap = parseFloat(
                getComputedStyle(elements.floating).getPropertyValue('--space-2'),
              )
              const left = Math.max(gap, Math.min(x, viewport.clientWidth - floating.width - gap))
              const above = reference.y - floating.height - gap
              const below = reference.y + reference.height + gap
              const dx = reference.x - anchor.selection.x
              const dy = reference.y - anchor.selection.y
              const coversText = anchor.previousText.some(
                (text) =>
                  above < text.bottom + dy &&
                  above + floating.height > text.top + dy &&
                  left < text.right + dx &&
                  left + floating.width > text.left + dx,
              )
              return {
                x: left,
                y:
                  above >= gap && !coversText
                    ? above
                    : Math.max(gap, Math.min(below, viewport.clientHeight - floating.height - gap)),
              }
            },
          },
        ],
      }}
    >
      <Toolbar />
    </GenericPopover>
  )
}
