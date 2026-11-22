import { Plus } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels } from '@/api/hooks'
import type { Level, Project, Workspace } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { canEditIn } from '@/features/pages/roles'
import { timeAgo } from '@/features/pages/time'
import { cn } from '@/lib/cn'
import { usePreviewUrl, useWhiteboards } from './api'
import type { Whiteboard } from './api'
import { BoardIcon } from './BoardIcon'
import { whiteboardPaths } from './paths'
import { useWhiteboardActions } from './useWhiteboardActions'

/** The whiteboards of a project, for its home: a grid of previews to open, and a new one. */
export function ProjectBoards({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('whiteboards')
  const boards = useWhiteboards(project.id, true, true)
  const levels = useLevels(workspace.id)
  const actions = useWhiteboardActions(workspace, project)
  const canEdit = canEditIn(project)
  const showLevels = workspace.kind !== 'personal'

  // Readers of a project without whiteboards have nothing to do here.
  if (!canEdit && boards.data?.length === 0) return null
  const empty = boards.data?.length === 0
  const newButton = () => (
    <Button size="sm" loading={actions.creating} onClick={() => actions.createWhiteboard()}>
      <Plus aria-hidden className={iconSm} />
      {t('project.new')}
    </Button>
  )

  return (
    <section aria-labelledby="project-boards" className="mt-10">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2
          id="project-boards"
          className="mr-auto font-display text-xl leading-snug font-semibold tracking-heading"
        >
          {t('project.title')}
        </h2>
        {canEdit ? newButton() : null}
      </div>
      {boards.isPending ? (
        <div aria-busy className={grid}>
          <span className="sr-only">{t('project.loading')}</span>
          <Skeleton className="aspect-[4/3] h-auto rounded-lg" />
          <Skeleton className="aspect-[4/3] h-auto rounded-lg" />
        </div>
      ) : boards.isError ? (
        <LoadError error={boards.error} onRetry={boards.refetch} className="p-0" />
      ) : empty ? (
        <p className="border-t border-border pt-4 text-sm text-fg-muted">
          {t('project.emptyTitle')}
        </p>
      ) : (
        <ul className={grid}>
          {boards.data.map((board) => (
            <BoardCard
              key={board.id}
              href={whiteboardPaths.board(workspace.slug, project.slug, board.id)}
              board={board}
              level={
                showLevels ? levels.data?.find((item) => item.rank === board.level_rank) : undefined
              }
            />
          ))}
        </ul>
      )}
    </section>
  )
}

const grid = 'grid grid-cols-[repeat(auto-fill,minmax(13rem,1fr))] gap-x-4 gap-y-5'

function BoardCard({ href, board, level }: { href: string; board: Whiteboard; level?: Level }) {
  const { t, i18n } = useTranslation('whiteboards')
  const title = board.title || t('untitled')
  const placeholder = (
    <span className="grid h-full place-items-center text-xs text-fg-subtle">
      <span className="grid justify-items-center gap-1.5">
        <BoardIcon className="size-5 stroke-[1.5]" />
        {t('project.blank')}
      </span>
    </span>
  )
  return (
    <li>
      <Link
        to={href}
        className="group/card press grid gap-2.5 rounded-lg focus-visible:outline-none [&:focus-visible>:first-child]:shadow-focus"
      >
        <span
          className={cn(
            'relative block aspect-[4/3] overflow-hidden rounded-lg border border-border shadow-control transition-[border-color,box-shadow] duration-(--duration-fast) ease-out group-hover/card:border-border-strong group-hover/card:shadow-pop',
            board.has_preview ? 'bg-raised' : 'bg-subtle',
          )}
        >
          {board.has_preview || board.preview_pending ? (
            <Preview board={board} title={title} fallback={placeholder} />
          ) : (
            placeholder
          )}
        </span>
        <span className="grid gap-0.5 px-0.5">
          <span className="flex min-w-0 items-center gap-2">
            {board.icon ? <BoardIcon icon={board.icon} /> : null}
            <span
              className={cn(
                'min-w-0 flex-1 truncate text-sm font-semibold',
                !board.title && 'font-medium text-fg-subtle',
              )}
            >
              {title}
            </span>
            {level ? <LevelTag level={level} /> : null}
          </span>
          <span className="text-xs text-fg-subtle">
            {timeAgo(board.updated_at, i18n.resolvedLanguage ?? 'en')}
          </span>
        </span>
      </Link>
    </li>
  )
}

/** The stored preview, or a light outline of the scene while the preview is pending. */
function Preview({
  board,
  title,
  fallback,
}: {
  board: Whiteboard
  title: string
  fallback: ReactNode
}) {
  const { t } = useTranslation('whiteboards')
  const previewUrl = usePreviewUrl(board)
  const src = board.has_preview ? previewUrl : `${previewUrl}&outline=true`
  const [shown, setShown] = useState<{ src: string; failed: boolean } | null>(null)
  const loaded = shown?.src === src
  if (loaded && shown.failed) return fallback
  return (
    <>
      {loaded ? null : <Skeleton className="absolute inset-0 h-auto rounded-none" />}
      <img
        src={src}
        alt={t(board.has_preview ? 'project.previewAlt' : 'project.outlineAlt', { title })}
        loading="lazy"
        onLoad={() => setShown({ src, failed: false })}
        onError={() => setShown({ src, failed: true })}
        className={cn(
          'h-full w-full object-contain p-3 transition-opacity duration-(--duration-base) ease-out motion-reduce:transition-none',
          // Drawn on white; shown the way the canvas shows it in the dark theme. The
          // blend drops the image's own background into the tile in both themes.
          'mix-blend-darken [[data-theme=dark]_&]:mix-blend-lighten [[data-theme=dark]_&]:hue-rotate-180 [[data-theme=dark]_&]:invert-[93%]',
          loaded ? (board.has_preview ? 'opacity-100' : 'opacity-40') : 'opacity-0',
        )}
      />
    </>
  )
}
