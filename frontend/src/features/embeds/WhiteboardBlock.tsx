/*
 * A whiteboard shown in a page (layout in backend pages/document.py): a
 * `whiteboard` block that keeps only the board's id. The title and the preview
 * are read for the person looking, so a reader without access sees a calm
 * placeholder and nothing else. The board opens over the page to draw.
 */
import { createReactBlockSpec } from '@blocknote/react'
import { ArrowUpRight, Maximize2 } from 'lucide-react'
import { useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import {
  fetchWhiteboard,
  usePreviewUrl,
  useRestoreWhiteboard,
  whiteboardKeys,
} from '@/features/whiteboards/api'
import type { Whiteboard } from '@/features/whiteboards/api'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { clampHeight, embedState } from './embedState'
import { failureOf, LoadFailed, Removed, Restricted, useHost, useNear, useTarget } from './parts'
import { openBoard } from './state'

export const BOARD_HEIGHT = { initial: 320, min: 160, max: 720 }

export const whiteboardBlockSpec = createReactBlockSpec(
  {
    type: 'whiteboard',
    propSchema: {
      whiteboardId: { default: '' },
      height: { default: BOARD_HEIGHT.initial },
      caption: { default: '' },
    },
    content: 'none',
  },
  {
    // Clicks inside the embed (view tabs, filters, cells) belong to it: the editor must not
    // turn them into a selection of the whole block.
    meta: { selectable: false },
    render: function WhiteboardRender({ block, editor }) {
      return (
        <WhiteboardEmbed
          blockId={block.id}
          whiteboardId={block.props.whiteboardId}
          height={block.props.height}
          caption={block.props.caption}
          editable={editor.isEditable}
          onChange={(props) => editor.updateBlock(block, { props })}
          onRemove={() => editor.removeBlocks([block])}
        />
      )
    },
    // Outside Syna, a link to the board.
    toExternalHTML: function WhiteboardExternal({ block }) {
      return (
        <p>
          <a href={`/whiteboards/${block.props.whiteboardId}`}>
            {block.props.caption || 'Whiteboard'}
          </a>
        </p>
      )
    },
  },
)

interface EmbedProps {
  blockId: string
  whiteboardId: string
  height: number
  caption: string
  editable: boolean
  onChange: (props: { height?: number; caption?: string }) => void
  onRemove: () => void
}

function WhiteboardEmbed(props: EmbedProps) {
  const { t } = useTranslation('embeds')
  const host = useHost()
  const notify = useToast()
  const restore = useRestoreWhiteboard()
  const { whiteboardId, height, editable } = props
  // Many boards on one page are not all read at once: each waits until it comes near.
  const [ref, near] = useNear<HTMLDivElement>()
  const board = useTarget(
    whiteboardKeys.board(whiteboardId),
    () => fetchWhiteboard(whiteboardId),
    near,
  )
  const listed = host.references?.data?.whiteboards.find(
    (item) => item.whiteboard_id === whiteboardId,
  )?.state
  const state = embedState({
    listed,
    target: board.data ? { trashed: board.data.trashed_at !== null } : undefined,
    failure: board.isPending ? null : failureOf(board.error),
  })

  let body
  if (!near || state === 'loading') {
    body = <Skeleton className="w-full rounded-lg" style={{ height }} />
  } else if (state === 'restricted') {
    body = <Restricted />
  } else if (state === 'error') {
    body = <LoadFailed onRetry={() => void board.refetch()} />
  } else if (state === 'removed') {
    const mayRestore = board.data !== undefined && roleCanEdit(board.data.role)
    body = (
      <Removed
        title={t('whiteboard.removed')}
        restoring={restore.isPending}
        onRestore={
          mayRestore
            ? () =>
                restore.mutate(whiteboardId, {
                  onError: (error) =>
                    notify({
                      tone: 'error',
                      title: t('whiteboard.restoreFailed'),
                      description: errorMessage(error),
                    }),
                })
            : undefined
        }
        onRemoveBlock={editable ? props.onRemove : undefined}
      />
    )
  } else {
    body = (
      <Available
        {...props}
        board={board.data!}
        projectSlug={host.projectSlug(board.data!.project_id)}
      />
    )
  }

  return (
    <div
      ref={ref}
      className="syna-embed w-full py-1"
      data-embed="whiteboard"
      contentEditable={false}
      suppressContentEditableWarning
    >
      {body}
    </div>
  )
}

function Available({
  blockId,
  board,
  projectSlug,
  height,
  caption,
  editable,
  onChange,
}: EmbedProps & { board: Whiteboard; projectSlug: string | undefined }) {
  const { t } = useTranslation('embeds')
  const { t: tBoards } = useTranslation('whiteboards')
  const host = useHost()
  const title = board.title || tBoards('untitled')
  const [drag, setDrag] = useState<number | null>(null)
  const start = useRef<{ y: number; height: number } | null>(null)
  const [ratio, setRatio] = useState<number | null>(null)
  const frame = useRef<HTMLButtonElement>(null)
  // Until someone sets a height, the board takes the page's width and the height it needs.
  const natural = drag === null && height === BOARD_HEIGHT.initial && board.has_preview && ratio
  const shown = drag ?? height
  const heightNow = () => (natural ? (frame.current?.offsetHeight ?? height) : height)
  const href =
    host.workspace && projectSlug
      ? whiteboardPaths.board(host.workspace.slug, projectSlug, board.id)
      : undefined
  const open = () =>
    openBoard({ hostId: host.references?.pageId ?? '', whiteboardId: board.id, blockId })
  // A board drawn on without a preview yet (an agent drew it) is not called empty.
  const placeholder = (
    <span className="grid h-full place-items-center text-sm text-fg-subtle">
      <span className="grid justify-items-center gap-1.5">
        <BoardIcon className="size-5 stroke-[1.5]" />
        {board.version > 0
          ? t('whiteboard.noPreview')
          : editable || roleCanEdit(board.role)
            ? t('whiteboard.emptyEditor')
            : t('whiteboard.empty')}
      </span>
    </span>
  )

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    const from = heightNow()
    start.current = { y: event.clientY, height: from }
    setDrag(from)
  }
  function onPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (!start.current) return
    const next = start.current.height + event.clientY - start.current.y
    setDrag(clampHeight(next, BOARD_HEIGHT.min, BOARD_HEIGHT.max))
  }
  function onPointerUp() {
    if (start.current && drag !== null && drag !== start.current.height) onChange({ height: drag })
    start.current = null
    setDrag(null)
  }

  return (
    <figure className="group/embed m-0 grid gap-1.5">
      <div className="flex min-h-7 items-center gap-2 pl-0.5">
        <BoardIcon icon={board.icon} className="size-4 text-fg-subtle" />
        <span
          className={cn(
            'min-w-0 flex-1 truncate text-sm font-medium text-fg',
            !board.title && 'text-fg-subtle',
          )}
        >
          {title}
        </span>
        <span className="flex items-center gap-0.5 opacity-0 transition-opacity duration-(--duration-fast) group-focus-within/embed:opacity-100 group-hover/embed:opacity-100 pointer-coarse:opacity-100">
          <IconButton
            size="xs"
            label={t('whiteboard.openHere', { title })}
            icon={<Maximize2 aria-hidden className={iconSm} />}
            onClick={open}
          />
          {href ? (
            <Link
              to={href}
              aria-label={t('whiteboard.openAsPage', { title })}
              title={t('whiteboard.openAsPageShort')}
              className="grid size-6 place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
            >
              <ArrowUpRight aria-hidden className={iconSm} />
            </Link>
          ) : null}
        </span>
      </div>
      <div className="relative">
        <button
          ref={frame}
          type="button"
          data-embed-open=""
          onClick={open}
          aria-label={t('whiteboard.openHere', { title })}
          className={cn(
            'relative block w-full cursor-zoom-in overflow-hidden rounded-lg border border-border transition-[border-color,box-shadow] duration-(--duration-fast) ease-out hover:border-border-strong focus-visible:shadow-focus focus-visible:outline-none',
            board.has_preview ? 'bg-raised' : 'bg-subtle',
          )}
          style={
            natural
              ? { aspectRatio: ratio, minHeight: BOARD_HEIGHT.min, maxHeight: BOARD_HEIGHT.max }
              : { height: shown }
          }
        >
          {board.has_preview ? (
            <Preview board={board} title={title} fallback={placeholder} onRatio={setRatio} />
          ) : (
            placeholder
          )}
        </button>
        {editable ? (
          <div
            role="separator"
            aria-orientation="horizontal"
            aria-label={t('whiteboard.resize')}
            aria-valuenow={shown}
            aria-valuemin={BOARD_HEIGHT.min}
            aria-valuemax={BOARD_HEIGHT.max}
            tabIndex={0}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onKeyDown={(event) => {
              const step = event.key === 'ArrowDown' ? 40 : event.key === 'ArrowUp' ? -40 : 0
              if (!step) return
              event.preventDefault()
              onChange({
                height: clampHeight(heightNow() + step, BOARD_HEIGHT.min, BOARD_HEIGHT.max),
              })
            }}
            className="absolute inset-x-0 -bottom-1.5 flex h-3 cursor-ns-resize touch-none justify-center opacity-0 transition-opacity duration-(--duration-fast) group-hover/embed:opacity-100 focus-visible:opacity-100 focus-visible:outline-none data-[active=true]:opacity-100 pointer-coarse:opacity-100"
            data-active={drag !== null}
          >
            <span className="mt-1 h-1 w-10 rounded-full bg-border-strong" />
          </div>
        ) : null}
      </div>
      <Caption
        caption={caption}
        editable={editable}
        onChange={(next) => onChange({ caption: next })}
      />
    </figure>
  )
}

/** A line under the board, as images have. Readers see it only when there is one. */
export function Caption({
  caption,
  editable,
  onChange,
}: {
  caption: string
  editable: boolean
  onChange: (caption: string) => void
}) {
  const { t } = useTranslation('embeds')
  const [value, setValue] = useState(caption)
  const [seen, setSeen] = useState(caption)
  if (seen !== caption) {
    setSeen(caption)
    setValue(caption)
  }
  if (!editable) {
    return caption ? (
      <figcaption className="px-0.5 text-sm text-fg-subtle">{caption}</figcaption>
    ) : null
  }
  const save = () => {
    const next = value.trim()
    if (next !== caption) onChange(next)
  }
  return (
    <figcaption
      className={cn(
        'px-0.5',
        !caption &&
          'opacity-0 group-focus-within/embed:opacity-100 group-hover/embed:opacity-100 pointer-coarse:opacity-100',
      )}
    >
      <input
        value={value}
        maxLength={300}
        aria-label={t('caption.label')}
        placeholder={t('caption.placeholder')}
        onChange={(event) => setValue(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            event.currentTarget.blur()
          } else if (event.key === 'Escape') {
            setValue(caption)
            event.currentTarget.blur()
          }
        }}
        className="w-full bg-transparent text-sm text-fg-subtle outline-none placeholder:text-fg-disabled focus:text-fg-muted"
      />
    </figcaption>
  )
}

/** The picture an editor's client drew of the board, as the project's grid shows it. */
function Preview({
  board,
  title,
  fallback,
  onRatio,
}: {
  board: Whiteboard
  title: string
  fallback: ReactNode
  /** Width over height of the picture, once it is known. */
  onRatio: (ratio: number) => void
}) {
  const { t } = useTranslation('embeds')
  const src = usePreviewUrl(board)
  const [shown, setShown] = useState<{ src: string; failed: boolean } | null>(null)
  const loaded = shown?.src === src
  if (loaded && shown.failed) return fallback
  return (
    <>
      {loaded ? null : <Skeleton className="absolute inset-0 h-auto rounded-none" />}
      <img
        src={src}
        alt={t('whiteboard.previewAlt', { title })}
        draggable={false}
        loading="lazy"
        onLoad={({ currentTarget: { naturalWidth, naturalHeight } }) => {
          setShown({ src, failed: false })
          // An empty board is a picture four pixels wide: it keeps the usual height.
          if (naturalWidth > 4) onRatio(naturalWidth / naturalHeight)
        }}
        onError={() => setShown({ src, failed: true })}
        className={cn(
          'absolute inset-0 h-full w-full object-contain p-2 transition-opacity duration-(--duration-base) ease-out motion-reduce:transition-none',
          'mix-blend-darken [[data-theme=dark]_&]:mix-blend-lighten [[data-theme=dark]_&]:hue-rotate-180 [[data-theme=dark]_&]:invert-[93%]',
          loaded ? 'opacity-100' : 'opacity-0',
        )}
      />
    </>
  )
}
