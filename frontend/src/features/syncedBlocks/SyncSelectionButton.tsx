import { useBlockNoteEditor, useComponentsContext, useEditorState } from '@blocknote/react'
import { RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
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
}

interface Shape {
  id: string
  type: string
  content?: unknown
  children: Shape[]
}

const runs = (block: Shape): Run[] => (Array.isArray(block.content) ? block.content : []) as Run[]

// Text only: a link or an inline element (a mention, a citation) would be lost.
const onlyText = (block: Shape): boolean =>
  TEXT_BLOCKS.has(block.type) &&
  runs(block).every((run) => run.type === 'text') &&
  block.children.every(onlyText)

/** The selected blocks, when they can become one synced block: text only, side by side. */
export function syncableSelection(editor: PageEditor): string[] {
  const blocks = (editor.getSelection()?.blocks ?? []) as Shape[]
  const [first] = blocks
  if (!first) return []
  const parent = editor.getParentBlock(first.id)?.id
  const fits = blocks.every(
    (block) => onlyText(block) && editor.getParentBlock(block.id)?.id === parent,
  )
  return fits ? blocks.map((block) => block.id) : []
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
    selector: ({ editor }) => syncableSelection(editor as unknown as PageEditor).join(' '),
  })
  if (!enabled || !references?.canEdit || !editor.isEditable || !selected) return null
  const failure = (error: unknown) =>
    isApiError(error, 409) && error.code === 'synced_block.blocks_missing'
      ? t('selection.moved')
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
      onClick={() =>
        create.mutate(
          { pageId: references.pageId, replaceIds: selected.split(' ') },
          {
            onSuccess: () => notify({ tone: 'success', title: t('selection.created') }),
            onError: (error) =>
              notify({ tone: 'error', title: t('selection.failed'), description: failure(error) }),
          },
        )
      }
    >
      {t('selection.sync')}
    </Components.FormattingToolbar.Button>
  )
}
