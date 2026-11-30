import { useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { Suspense, useCallback, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useMe } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import { veilClasses } from '@/components/ui/Dialog'
import { iconSm } from '@/components/ui/icon'
import { Spinner } from '@/components/ui/Spinner'
import { SyncIndicator } from '@/features/pages/page/SyncIndicator'
import { isStopped } from '@/features/pages/page/syncStatus'
import type { SyncStatus } from '@/features/pages/page/syncStatus'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { useWhiteboard, whiteboardKeys } from '@/features/whiteboards/api'
import type { Whiteboard } from '@/features/whiteboards/api'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { download } from '@/features/whiteboards/board/download'
import type { BoardControls } from '@/features/whiteboards/board/types'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { useToast } from '@/lib/toast'
import { useHost } from './parts'
import { openBoard, useOpenBoard } from './state'

const WhiteboardCanvas = lazyWithRecovery(
  () => import('@/features/whiteboards/board/WhiteboardCanvas'),
)

/** Puts the keyboard back on the block the board was opened from. */
function focusBlock(blockId: string) {
  requestAnimationFrame(() => {
    document
      .querySelector<HTMLElement>(
        `.syna-editor [data-id="${CSS.escape(blockId)}"] [data-embed-open]`,
      )
      ?.focus({ preventScroll: true })
  })
}

/**
 * The whiteboard of a block, opened over the page to draw. The page stays where
 * it was underneath: Escape or the close button return to the same place.
 */
export function WhiteboardOverlay() {
  const host = useHost()
  const asked = useOpenBoard()
  const open = asked && asked.hostId === host.references?.pageId ? asked : null
  const queryClient = useQueryClient()
  const board = useWhiteboard(open?.whiteboardId)
  const contentRef = useRef<HTMLDivElement>(null)
  if (!open) return null
  const close = () => {
    openBoard(null)
    // Refresh the preview shown in the block.
    void queryClient.invalidateQueries({ queryKey: whiteboardKeys.board(open.whiteboardId) })
    focusBlock(open.blockId)
  }
  return (
    <DialogPrimitive.Root open onOpenChange={(next) => (next ? undefined : close())}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content
          ref={contentRef}
          aria-describedby={undefined}
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            contentRef.current?.focus({ preventScroll: true })
          }}
          onEscapeKeyDown={(event) => {
            // Escape belongs to the board first: it ends typing a label, a selection or a
            // tool. Once the board has nothing to let go of, Escape closes it.
            const target = event.target as HTMLElement | null
            const content = contentRef.current
            if (
              target?.closest('textarea, input') ||
              content?.querySelector('.excalidraw .selected-shape-actions')
            ) {
              event.preventDefault()
            }
          }}
          className="glass-modal fixed inset-0 z-(--z-modal) flex flex-col overflow-hidden text-fg outline-none data-[state=open]:anim-rise sm:inset-3 sm:rounded-xl"
        >
          {board.data ? (
            <Board board={board.data} focusFrom={contentRef} onClose={close} />
          ) : (
            <>
              <DialogPrimitive.Title className="sr-only">
                <BoardTitleFallback />
              </DialogPrimitive.Title>
              <div className="grid flex-1 place-items-center">
                <Spinner />
              </div>
            </>
          )}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

function BoardTitleFallback() {
  const { t } = useTranslation('embeds')
  return <>{t('whiteboard.loading')}</>
}

function Board({
  board,
  focusFrom,
  onClose,
}: {
  board: Whiteboard
  focusFrom: RefObject<HTMLElement | null>
  onClose: () => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tBoards } = useTranslation('whiteboards')
  const host = useHost()
  const notify = useToast()
  const queryClient = useQueryClient()
  const me = useMe().data!
  const controlsRef = useRef<BoardControls | null>(null)
  const [status, setStatus] = useState<SyncStatus>({ kind: 'loading' })
  const [progress, setProgress] = useState<number | null>(null)
  const title = board.title || tBoards('untitled')
  const trashed = board.trashed_at !== null
  const canEdit = roleCanEdit(board.role) && !trashed
  const slug = host.projectSlug(board.project_id)
  const href =
    host.workspace && slug ? whiteboardPaths.board(host.workspace.slug, slug, board.id) : undefined

  const onStatus = useCallback(
    (next: SyncStatus) =>
      setStatus((current) => (JSON.stringify(current) === JSON.stringify(next) ? current : next)),
    [],
  )
  const onPeople = useCallback(() => undefined, [])
  const onUploadFailed = useCallback(
    () => notify({ tone: 'error', title: tBoards('upload.failed', { name: tBoards('kind') }) }),
    [notify, tBoards],
  )
  const onPreviewChanged = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: whiteboardKeys.board(board.id) })
    void queryClient.invalidateQueries({ queryKey: whiteboardKeys.list(board.project_id) })
  }, [queryClient, board.id, board.project_id])
  const onDownload = useCallback(
    async (kind: 'png' | 'svg') => {
      const image = await controlsRef.current?.exportImage(kind).catch(() => null)
      if (image) download(image, `${title.replace(/[\\/:*?"<>|]+/g, ' ')}.${kind}`)
      else notify({ title: tBoards('board.exportEmpty') })
    },
    [notify, tBoards, title],
  )

  return (
    <>
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-glass-divider px-3">
        <BoardIcon icon={board.icon} className="size-4 text-fg-subtle" />
        <DialogPrimitive.Title className="min-w-0 truncate text-sm font-semibold">
          {title}
        </DialogPrimitive.Title>
        <span className="ml-1 hidden sm:inline-flex">
          <SyncIndicator status={status} readOnly={!canEdit} uploadProgress={progress} />
        </span>
        <span className="flex-1" />
        {href ? (
          <Button size="sm" variant="ghost" asChild>
            <Link to={href} onClick={() => openBoard(null)}>
              <ArrowUpRight aria-hidden className={iconSm} />
              {t('whiteboard.openAsPageShort')}
            </Link>
          </Button>
        ) : null}
        <IconButton
          size="sm"
          label={t('whiteboard.close')}
          icon={<X aria-hidden className={iconSm} />}
          onClick={onClose}
        />
      </header>
      <div className="relative min-h-0 flex-1 bg-raised">
        <Suspense
          fallback={
            <div className="grid h-full place-items-center">
              <Spinner />
            </div>
          }
        >
          <WhiteboardCanvas
            whiteboardId={board.id}
            hasPreview={board.has_preview}
            snapshot={trashed}
            autoFocus
            focusFrom={focusFrom}
            user={{ id: me.user.id, name: me.user.name }}
            canEdit={canEdit}
            editable={canEdit && !isStopped(status)}
            onStatus={onStatus}
            onPeople={onPeople}
            onUploadProgress={setProgress}
            onUploadFailed={onUploadFailed}
            onPreviewChanged={onPreviewChanged}
            onDownload={(kind) => void onDownload(kind)}
            controlsRef={controlsRef}
          />
        </Suspense>
      </div>
    </>
  )
}
