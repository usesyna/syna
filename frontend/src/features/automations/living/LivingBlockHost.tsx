import { useBlockNoteEditor } from '@blocknote/react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { findBlock } from '@/features/pages/editor/blocks'
import { useReferences } from '@/features/pages/editor/references'
import type { PageEditor } from '@/features/pages/editor/schema'
import { useToast } from '@/lib/toast'
import { onOpenLivingBlockDialog } from './events'
import type { OpenRequest } from './events'
import { asOwnChange } from './guard'
import { LivingBlockDialog } from './LivingBlockDialog'
import { LivingBlockDialogs } from './LivingBlockDialogs'

type AnyBlock = PageEditor['document'][number]

function isEmptyParagraph(block: AnyBlock | undefined): boolean {
  return (
    block?.type === 'paragraph' &&
    Array.isArray(block.content) &&
    block.content.length === 0 &&
    block.children.length === 0
  )
}

type Transaction = Parameters<Parameters<PageEditor['transact']>[0]>[0]

/**
 * Takes the empty line away as a plain node. The editor's own removal tidies the layout around
 * it, and a column list whose other columns are still empty would dissolve. A line alone in its
 * column stays: the column needs it.
 */
function removeLine(tr: Transaction, id: string) {
  let at: number | null = null
  tr.doc.descendants((node, pos) => {
    if (at !== null) return false
    if (node.type.name === 'blockContainer' && node.attrs.id === id) {
      at = pos
      return false
    }
    return true
  })
  if (at === null) return
  const node = tr.doc.nodeAt(at)
  if (node && tr.doc.resolve(at).parent.childCount > 1) tr.delete(at, at + node.nodeSize)
}

/** The block itself, or the living block it is inside of: the server places blocks among the page's own. */
function outsideLivingBlocks(editor: PageEditor, id: string): string {
  let current: AnyBlock | undefined = editor.getBlock(id)
  let anchor = id
  while (current) {
    if (current.type === 'livingBlock') anchor = current.id
    current = editor.getParentBlock(current.id) as AnyBlock | undefined
  }
  return anchor
}

function scrollToBlock(id: string) {
  requestAnimationFrame(() => {
    const element = document.querySelector(`.syna-editor [data-id="${CSS.escape(id)}"]`)
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    element?.scrollIntoView({ block: 'center', behavior: reduce ? 'auto' : 'smooth' })
  })
}

/**
 * Opens the living block dialog for the page in the editor and, once the
 * server has added the block at the end of the page, moves it to where the
 * slash menu was opened.
 */
export function LivingBlockHost() {
  const { t } = useTranslation('automations')
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const references = useReferences()
  const notify = useToast()
  const [request, setRequest] = useState<OpenRequest | null>(null)
  const placing = useRef<{ ruleId: string; emptyId?: string } | null>(null)
  const placeNow = useRef<() => void>(() => {})
  const canEdit = references?.canEdit ?? false

  useEffect(
    () =>
      onOpenLivingBlockDialog((next) => {
        if (!canEdit) {
          notify({ tone: 'error', title: t('living.editorsOnly') })
          return
        }
        setRequest(next)
      }),
    [canEdit, notify, t],
  )

  // The server puts the block where the cursor was. What is left to do here: an empty line the
  // slash menu was opened on is taken away once the block has arrived, and the block is shown.
  useEffect(() => {
    const place = () => {
      const target = placing.current
      if (!target) return
      // Anywhere in the page: the place may be inside a column.
      const found = findBlock(
        editor.document,
        (block) =>
          block.type === 'livingBlock' &&
          (block.props as { ruleId?: string }).ruleId === target.ruleId,
      )
      if (!found) return
      placing.current = null
      const empty = target.emptyId ? editor.getBlock(target.emptyId) : undefined
      if (empty && isEmptyParagraph(empty)) {
        asOwnChange(() => editor.transact((tr) => removeLine(tr, empty.id)))
      }
      scrollToBlock(found.id)
    }
    placeNow.current = place
    const unsubscribe = editor.onChange(place)
    return () => {
      unsubscribe?.()
    }
  }, [editor])

  // Where the cursor is, as the server knows the page: a block of its own, never one a living block wrote.
  const afterBlockId = request?.anchorId ? outsideLivingBlocks(editor, request.anchorId) : null

  if (!references) return null
  return (
    <>
      <LivingBlockDialogs pageId={references.pageId} />
      <LivingBlockDialog
        open={request !== null}
        onOpenChange={(open) => !open && setRequest(null)}
        pageId={references.pageId}
        workspace={references.workspace}
        afterBlockId={afterBlockId}
        onCreated={(ruleId) => {
          placing.current = { ruleId, emptyId: request?.anchorId }
          setRequest(null)
          // The block may have arrived before the answer did.
          setTimeout(() => placeNow.current(), 0)
        }}
      />
    </>
  )
}
