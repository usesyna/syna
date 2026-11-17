import { useBlockNoteEditor } from '@blocknote/react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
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
  const placing = useRef<{ ruleId: string; anchorId?: string } | null>(null)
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

  useEffect(() => {
    const place = () => {
      const target = placing.current
      if (!target) return
      const found = editor.document.find(
        (block) =>
          block.type === 'livingBlock' &&
          (block.props as { ruleId?: string }).ruleId === target.ruleId,
      )
      if (!found) return
      placing.current = null
      const anchor = target.anchorId ? editor.getBlock(target.anchorId) : undefined
      if (!anchor || anchor.id === found.id) {
        scrollToBlock(found.id)
        return
      }
      const copy = { type: found.type, props: found.props, children: found.children } as Parameters<
        PageEditor['insertBlocks']
      >[0][number]
      let placed: AnyBlock[] = []
      asOwnChange(() =>
        editor.transact(() => {
          editor.removeBlocks([found.id])
          placed = isEmptyParagraph(anchor)
            ? editor.replaceBlocks([anchor.id], [copy]).insertedBlocks
            : editor.insertBlocks([copy], anchor.id, 'after')
        }),
      )
      if (placed[0]) scrollToBlock(placed[0].id)
    }
    placeNow.current = place
    const unsubscribe = editor.onChange(place)
    return () => {
      unsubscribe?.()
    }
  }, [editor])

  if (!references) return null
  return (
    <>
      <LivingBlockDialogs pageId={references.pageId} />
      <LivingBlockDialog
        open={request !== null}
        onOpenChange={(open) => !open && setRequest(null)}
        pageId={references.pageId}
        workspace={references.workspace}
        onCreated={(ruleId) => {
          placing.current = { ruleId, anchorId: request?.anchorId }
          setRequest(null)
          // The block may have arrived before the answer did.
          setTimeout(() => placeNow.current(), 0)
        }}
      />
    </>
  )
}
