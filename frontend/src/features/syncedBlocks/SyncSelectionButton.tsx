import { useBlockNoteEditor, useComponentsContext, useEditorState } from '@blocknote/react'
import { RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { getSession, whenApplied } from '@/features/pages/editor/realtimeSession'
import { useReferences } from '@/features/pages/editor/references'
import type { PageEditor } from '@/features/pages/editor/schema'
import { useToast } from '@/lib/toast'
import { useCreateSyncedBlock, useSyncedBlocksEnabled } from './api'

/** The blocks whose text may become a synced block (backend: `document.SYNCABLE_BLOCKS`). */
const TEXT_BLOCKS = new Set([
  'paragraph',
  'heading',
  'quote',
  'bulletListItem',
  'numberedListItem',
  'checkListItem',
  'toggleListItem',
])

interface Run {
  type: string
  text?: string
  styles?: Record<string, unknown>
}

/** A block of the selection, as the editor gives it. */
export interface SelectedBlock {
  id: string
  type: string
  content?: unknown
  children: SelectedBlock[]
}

const runs = (block: SelectedBlock): Run[] =>
  (Array.isArray(block.content) ? block.content : []) as Run[]

// Text only: a link or an inline element (a mention, a citation) would be lost.
const onlyText = (block: SelectedBlock): boolean =>
  TEXT_BLOCKS.has(block.type) &&
  runs(block).every((run) => run.type === 'text') &&
  block.children.every(onlyText)

/** The selected blocks, when they can become one synced block: text only, side by side. */
export function syncableSelection(editor: PageEditor): SelectedBlock[] {
  const blocks = (editor.getSelection()?.blocks ?? []) as SelectedBlock[]
  const [first] = blocks
  if (!first) return []
  const parent = editor.getParentBlock(first.id)?.id
  const fits = blocks.every(
    (block) => onlyText(block) && editor.getParentBlock(block.id)?.id === parent,
  )
  return fits ? blocks : []
}

const linesOf = (block: SelectedBlock): string[] => [
  runs(block)
    .map((run) => run.text ?? '')
    .join(''),
  ...block.children.flatMap(linesOf),
]

// The longest title of a synced block (backend: `synced_blocks.models.MAX_TITLE`).
const MAX_TITLE = 200
const LIST_BLOCKS = new Set([
  'bulletListItem',
  'numberedListItem',
  'checkListItem',
  'toggleListItem',
])

/** The text the blocks make a synced block of, as the server takes it
 * (`document.take_synced_text`): a first heading, wholly bold paragraph or paragraph
 * of at most 200 characters leading into a list is the title, less a closing colon; every other block a line,
 * nested ones included. */
export function syncedText(blocks: SelectedBlock[]): { title: string; lines: string[] } {
  const lines = blocks.flatMap(linesOf)
  const [first, following] = blocks
  const titled = (lines[0] ?? '').trim().replace(/:$/, '').trimEnd()
  const title =
    first?.type === 'heading' ||
    (first?.type === 'paragraph' &&
      ((following !== undefined &&
        LIST_BLOCKS.has(following.type) &&
        // Counted as the server counts: in characters, not UTF-16 units.
        [...titled].length <= MAX_TITLE) ||
        (runs(first).length > 0 && runs(first).every((run) => run.styles?.bold === true))))
  return title ? { title: titled, lines: lines.slice(1) } : { title: '', lines }
}

/** "Sync these blocks": the selected text becomes the original of a synced block, in place. */
export function SyncSelectionButton() {
  const { t } = useTranslation('syncedBlocks')
  const Components = useComponentsContext()!
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const enabled = useSyncedBlocksEnabled()
  const references = useReferences()
  const create = useCreateSyncedBlock()
  const notify = useToast()
  const selected = useEditorState({
    editor,
    selector: ({ editor }) =>
      syncableSelection(editor as unknown as PageEditor)
        .map((block) => block.id)
        .join(' '),
  })
  if (!enabled || !references?.canEdit || !editor.isEditable || !selected) return null
  const failure = (error: unknown) =>
    isApiError(error, 409) &&
    (error.code === 'synced_block.blocks_missing' || error.code === 'synced_block.blocks_changed')
      ? t('selection.moved')
      : isApiError(error, 409) && error.code === 'synced_block.derived_text'
        ? t('selection.derived')
        : isApiError(error, 422) && error.code === 'synced_block.not_text'
          ? t('selection.notText')
          : isApiError(error, 422) && error.code === 'synced_block.too_long'
            ? t('selection.tooLong')
            : errorMessage(error)
  return (
    <Components.FormattingToolbar.Button
      className="bn-button"
      label={t('selection.sync')}
      mainTooltip={t('selection.syncHelp')}
      icon={<RefreshCw aria-hidden />}
      isDisabled={create.isPending}
      onClick={async () => {
        const blocks = syncableSelection(editor)
        if (!blocks.length) return
        // The server takes the text it holds: first, every edit of this tab reaches it.
        await whenApplied(getSession(references.pageId).provider)
        create.mutate(
          {
            pageId: references.pageId,
            replaceIds: blocks.map((block) => block.id),
            seen: syncedText(blocks),
          },
          {
            onSuccess: () => notify({ tone: 'success', title: t('selection.created') }),
            onError: (error) =>
              notify({ tone: 'error', title: t('selection.failed'), description: failure(error) }),
          },
        )
      }}
    >
      {t('selection.sync')}
    </Components.FormattingToolbar.Button>
  )
}
