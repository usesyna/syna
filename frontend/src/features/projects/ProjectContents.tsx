import { useQuery } from '@tanstack/react-query'
import { LockKeyhole, Trash2, Workflow } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useLevels } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useWorkspaceDatabases } from '@/features/databases/api'
import { isPageNode, usePageChildren } from '@/features/pages/api'
import type { PageKind } from '@/features/pages/api'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { canEditIn } from '@/features/pages/roles'
import { timeAgo } from '@/features/pages/time'
import { useWhiteboards } from '@/features/whiteboards/api'
import type { Whiteboard } from '@/features/whiteboards/api'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { BoardThumbnail } from '@/features/whiteboards/BoardThumbnail'
import { whiteboardPaths } from '@/features/whiteboards/paths'

interface Entry {
  id: string
  title: string
  icon: string | null
  /** A page of this kind, or a whiteboard. */
  kind: PageKind | 'whiteboard'
  href: string
  level_rank: number
  updated_at: string
  private: boolean
  /** Where a private page nested in others is. */
  place?: string
  board?: Whiteboard
}

/** Everything at the top of a project in one list: pages, databases, then whiteboards. */
export function ProjectContents({
  workspace,
  project,
  before,
  empty,
}: {
  workspace: Workspace
  project: Project
  /** Above the list, when there is one. */
  before: ReactNode
  /** In place of everything, while the project has nothing. */
  empty: ReactNode
}) {
  const { t, i18n } = useTranslation('pages')
  const { t: tDatabases } = useTranslation('databases')
  const { t: tProjects } = useTranslation('projects')
  const { t: tBoards } = useTranslation('whiteboards')
  const pages = usePageChildren(project.id, null)
  const boards = useWhiteboards(project.id, true, true)
  const levels = useLevels(workspace.id)
  const databases = useWorkspaceDatabases(workspace.id)
  const [mine, setMine] = useState(false)
  const privatePages = useQuery({
    queryKey: ['pages', 'mine', project.id],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/private-pages', {
          params: { path: { project_id: project.id } },
        }),
      ),
  })
  const filtered = mine && Boolean(privatePages.data?.length)
  const showLevels = workspace.kind !== 'personal'

  if (pages.isPending || boards.isPending) {
    return (
      <div aria-busy className="grid gap-4 py-3">
        <span className="sr-only">{t('tree.loading')}</span>
        <Skeleton className="w-2/3" />
        <Skeleton className="w-1/2" />
      </div>
    )
  }
  if (pages.isError)
    return <LoadError error={pages.error} onRetry={pages.refetch} className="p-0" />
  if (boards.isError) {
    return <LoadError error={boards.error} onRetry={boards.refetch} className="p-0" />
  }

  const page = (node: Omit<Entry, 'href' | 'place'>, place?: string): Entry => ({
    ...node,
    href: pagePaths.page(workspace.slug, project.slug, node.id),
    place,
  })
  const entries: Entry[] = filtered
    ? (privatePages.data ?? []).map((item) =>
        page(item, item.breadcrumbs.map((crumb) => crumb.title || t('untitled')).join(' / ')),
      )
    : [
        ...pages.data.filter(isPageNode).map((node) => page(node)),
        ...boards.data.map((board) => ({
          id: board.id,
          title: board.title,
          icon: board.icon,
          kind: 'whiteboard' as const,
          href: whiteboardPaths.board(workspace.slug, project.slug, board.id),
          level_rank: board.level_rank,
          updated_at: board.updated_at,
          private: false,
          board,
        })),
      ]
  const trash = canEditIn(project) ? (
    <Button asChild variant="ghost" size="sm">
      <Link to={pagePaths.trash(workspace.slug, project.slug)}>
        <Trash2 aria-hidden className={iconSm} />
        {t('project.trash')}
      </Link>
    </Button>
  ) : null
  // Its last page may be in the trash: the way there stays.
  if (entries.length === 0)
    return (
      <>
        {empty}
        {trash ? <div className="mt-4">{trash}</div> : null}
      </>
    )

  return (
    <>
      {before}
      <section aria-labelledby="project-contents">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h2
            id="project-contents"
            className="mr-auto font-display text-xl leading-snug font-semibold tracking-heading"
          >
            {tProjects('home.contents')}
          </h2>
          {privatePages.data?.length ? (
            <Button
              variant="ghost"
              size="sm"
              aria-pressed={filtered}
              onClick={() => setMine(!filtered)}
            >
              {t('privacy.mine')}
            </Button>
          ) : null}
          {/* One database alone relates to nothing. */}
          {(databases.data ?? []).filter((item) => item.project_id === project.id).length > 1 ? (
            <Button asChild variant="ghost" size="sm">
              <Link to={pagePaths.databases(workspace.slug, project.slug)}>
                <Workflow aria-hidden className={iconSm} />
                {tDatabases('databaseMap.title')}
              </Link>
            </Button>
          ) : null}
          {trash}
        </div>
        <ul className="border-y border-border">
          {entries.map((entry) => {
            // The project's own level is in its header: a row says only a different one.
            const level =
              showLevels && entry.level_rank !== project.default_level_rank
                ? levels.data?.find((item) => item.rank === entry.level_rank)
                : undefined
            return (
              <li key={entry.id} className="border-b border-border last:border-b-0">
                <Link
                  data-navigation-intent
                  to={entry.href}
                  className="flex items-center gap-3 rounded-sm px-2 py-2.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle"
                >
                  {entry.kind === 'whiteboard' ? (
                    <BoardIcon icon={entry.icon} className="text-fg-subtle" />
                  ) : (
                    <PageIcon kind={entry.kind} icon={entry.icon} className="text-fg-subtle" />
                  )}
                  <span
                    className={
                      entry.title ? 'min-w-0 flex-1 truncate font-medium' : 'flex-1 text-fg-subtle'
                    }
                  >
                    {entry.title ||
                      (entry.kind === 'whiteboard' ? tBoards('untitled') : t('untitled'))}
                  </span>
                  {entry.private ? (
                    <LockKeyhole aria-label={t('privacy.private')} className={iconSm} />
                  ) : null}
                  {entry.place ? (
                    <span className="truncate text-xs text-fg-subtle">{entry.place}</span>
                  ) : null}
                  {entry.board ? <BoardThumbnail board={entry.board} /> : null}
                  {level ? <LevelTag level={level} /> : null}
                  <span className="hidden text-xs whitespace-nowrap text-fg-subtle sm:inline">
                    {timeAgo(entry.updated_at, i18n.language)}
                  </span>
                </Link>
              </li>
            )
          })}
        </ul>
      </section>
    </>
  )
}
