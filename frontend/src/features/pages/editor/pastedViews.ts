/*
 * The view of a database block pasted or dropped into a page. A view of the block's own
 * belongs to one block: a pasted copy of a block whose original is still in the page gets a
 * copy of that view, as a duplicated block does (BlockMenu), while a block moved (cut and
 * pasted, dragged) keeps its view.
 */
import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { viewForCopiedBlock } from '@/features/databases/api'
import { useToast } from '@/lib/toast'
import type { PageEditor } from './schema'

interface ChangedBlock {
  id: string
  type: string
  props: object
  children: ChangedBlock[]
}

export interface PastedDatabaseBlock {
  id: string
  databaseId: string
  viewId: string
  /** Another block of the page shows the same view: this one is a copy. */
  copied: boolean
}

function viewOf(block: ChangedBlock): { databaseId: string; viewId: string } | null {
  if (block.type !== 'databaseView') return null
  const { databaseId, viewId } = block.props as { databaseId?: unknown; viewId?: unknown }
  return typeof databaseId === 'string' && typeof viewId === 'string' && viewId
    ? { databaseId, viewId }
    : null
}

function* walk(blocks: readonly ChangedBlock[]): Generator<ChangedBlock> {
  for (const block of blocks) {
    yield block
    yield* walk(block.children)
  }
}

/** The database blocks naming a view that a paste or a drop inserted into the page. */
export function pastedDatabaseBlocks(
  changes: readonly { type: string; block: ChangedBlock; source: { type: string } }[],
  document: readonly ChangedBlock[],
): PastedDatabaseBlock[] {
  const inserted = new Map<string, ChangedBlock>()
  for (const change of changes) {
    if (change.type !== 'insert') continue
    if (change.source.type !== 'paste' && change.source.type !== 'drop') continue
    for (const block of walk([change.block])) inserted.set(block.id, block)
  }
  const pasted: PastedDatabaseBlock[] = []
  for (const block of inserted.values()) {
    const view = viewOf(block)
    if (!view) continue
    const copied = [...walk(document)].some(
      (other) =>
        other.id !== block.id && !inserted.has(other.id) && viewOf(other)?.viewId === view.viewId,
    )
    pasted.push({ id: block.id, ...view, copied })
  }
  return pasted
}

/** Gives pasted copies of database blocks their own copy of a view of their own. */
export function usePastedBlockViews(editor: PageEditor, pageId: string, enabled: boolean) {
  const queryClient = useQueryClient()
  const notify = useToast()
  const { t } = useTranslation('pages')
  useEffect(() => {
    if (!enabled) return
    // Only what this person pasted: a copy made by someone else is theirs to give a view.
    return editor.onChange((changed, { getChanges }) => {
      const blocks = pastedDatabaseBlocks(
        getChanges() as unknown as Parameters<typeof pastedDatabaseBlocks>[0],
        changed.document as unknown as ChangedBlock[],
      )
      for (const block of blocks) {
        viewForCopiedBlock(queryClient, block.databaseId, block.viewId, pageId, {
          moved: !block.copied,
        }).then(
          (viewId) => {
            if (viewId === block.viewId) return
            const current = changed.getBlock(block.id)
            // Changed or removed meanwhile: left as it is now.
            if (current?.type !== 'databaseView' || current.props.viewId !== block.viewId) return
            changed.updateBlock(block.id, { props: { viewId } })
          },
          (error: unknown) =>
            notify({
              tone: 'error',
              title: t('editor.pastedViewFailed'),
              description: errorMessage(error),
            }),
        )
      }
    }, false)
  }, [editor, pageId, enabled, queryClient, notify, t])
}
