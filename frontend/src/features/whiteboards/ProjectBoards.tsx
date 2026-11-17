import { Plus } from 'lucide-react'
import { useState } from 'react'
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
import { previewUrl, useWhiteboards } from './api'
import type { Whiteboard } from './api'
import { BoardIcon } from './BoardIcon'
import { whiteboardPaths } from './paths'
import { useWhiteboardActions } from './useWhiteboardActions'

/** The whiteboards of a project, for its home: a grid of previews to open, and a new one. */
export function ProjectBoards({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('whiteboards')
  const boards = useWhiteboards(project.id)
  const levels = useLevels(workspace.id)
  const actions = useWhiteboardActions(workspace, project)
  const canEdit = canEditIn(project)
  const showLevels = workspace.kind !== 'personal'

  // Readers of a project without whiteboards have nothing to do here.
  if (!canEdit && boards.data?.length === 0) return null

  return (
    <section aria-labelledby="project-boards" className="mt-10">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2
          id="project-boards"
          className="mr-auto font-display text-xl leading-snug font-semibold tracking-heading"
        >
          {t('project.title')}
        </h2>
        {canEdit ? (
          <Button size="sm" loading={actions.creating} onClick={actions.createWhiteboard}>
            <Plus aria-hidden className={iconSm} />
            {t('project.new')}
          </Button>
        ) : null}
      </div>
      {boards.isPending ? (
        <div aria-busy className="grid grid-cols-[repeat(auto-fill,minmax(13rem,1fr))] gap-4">
          <span className="sr-only">{t('project.loading')}</span>
          <Skeleton className="aspect-[4/3] h-auto rounded-md" />
          <Skeleton className="aspect-[4/3] h-auto rounded-md" />
        </div>
      ) : boards.isError ? (
        <LoadError error={boards.error} onRetry={boards.refetch} className="p-0" />
      ) : boards.data.length === 0 ? (
        <div className="grid gap-1 border-t border-border pt-4">
          <p className="font-semibold">{t('project.emptyTitle')}</p>
          <p className="max-w-120 text-fg-muted">{t('project.emptyBody')}</p>
        </div>
      ) : (
        <ul className="grid grid-cols-[repeat(auto-fill,minmax(13rem,1fr))] gap-4">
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

function BoardCard({ href, board, level }: { href: string; board: Whiteboard; level?: Level }) {
  const { t, i18n } = useTranslation('whiteboards')
  const title = board.title || t('untitled')
  return (
    <li>
      <Link
        to={href}
        className="group/card grid gap-2 rounded-md outline-offset-2 transition-transform duration-(--duration-fast) ease-out"
      >
        <span className="relative block aspect-[4/3] overflow-hidden rounded-md border border-border bg-surface transition-colors duration-(--duration-fast) ease-out group-hover/card:border-border-strong">
          {board.has_preview ? (
            <Preview board={board} title={title} />
          ) : (
            <span className="grid h-full place-items-center text-xs text-fg-subtle">
              <span className="grid justify-items-center gap-1.5">
                <BoardIcon className="size-5 stroke-[1.5]" />
                {t('project.blank')}
              </span>
            </span>
          )}
        </span>
        <span className="grid gap-0.5 px-0.5">
          <span className="flex min-w-0 items-center gap-2">
            <span
              className={cn(
                'min-w-0 flex-1 truncate font-medium',
                !board.title && 'text-fg-subtle',
              )}
            >
              {title}
            </span>
            {level ? <LevelTag level={level} /> : null}
          </span>
          <span className="text-xs text-fg-subtle">{timeAgo(board.updated_at, i18n.language)}</span>
        </span>
      </Link>
    </li>
  )
}

/** The picture an editor's client drew of the board, with a skeleton until it arrives. */
function Preview({ board, title }: { board: Whiteboard; title: string }) {
  const { t } = useTranslation('whiteboards')
  const [loaded, setLoaded] = useState(false)
  return (
    <>
      {loaded ? null : <Skeleton className="absolute inset-0 h-auto rounded-none" />}
      <img
        src={previewUrl(board)}
        alt={t('project.previewAlt', { title })}
        loading="lazy"
        onLoad={() => setLoaded(true)}
        onError={() => setLoaded(true)}
        className={cn(
          'h-full w-full object-contain p-3 transition-opacity duration-(--duration-base) ease-out motion-reduce:transition-none',
          // Drawn light; shown the way the canvas shows it in the dark theme.
          '[[data-theme=dark]_&]:hue-rotate-180 [[data-theme=dark]_&]:invert-[93%]',
          loaded ? 'opacity-100' : 'opacity-0',
        )}
      />
    </>
  )
}
