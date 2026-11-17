import { useQuery } from '@tanstack/react-query'
import type { UseQueryResult } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { iconSm } from '@/components/ui/icon'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { cn } from '@/lib/cn'
import { PageIcon } from './PageIcon'
import { pagePaths } from './paths'
import { timeAgo } from './time'

export type Backlink = Schemas['PageBacklink']

export function usePageBacklinks(pageId: string) {
  return useQuery({
    queryKey: ['pages', 'backlinks', pageId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/backlinks', { params: { path: { page_id: pageId } } }),
      ),
    staleTime: 30_000,
  })
}

/**
 * The pages that cite or link to something, among the ones the reader can open.
 * Nothing tells how many others there are.
 */
export function BacklinkList({
  workspace,
  backlinks,
  empty,
}: {
  workspace: Workspace
  backlinks: UseQueryResult<Backlink[]>
  /** Shown when no page points here; nothing is shown when omitted. */
  empty?: string
}) {
  const { t, i18n } = useTranslation('pages')
  const { t: tBoards } = useTranslation('whiteboards')
  const projects = useProjects(workspace.id).data ?? []
  if (backlinks.isPending) return <ListLoading rows={1} className="py-0" />
  if (backlinks.isError) return <p className="text-fg-subtle">{errorMessage(backlinks.error)}</p>
  if (!backlinks.data.length) return empty ? <p className="text-fg-subtle">{empty}</p> : null
  return (
    <ul className="-mx-2 grid">
      {backlinks.data.map((page) => {
        const project = projects.find((entry) => entry.id === page.project_id)
        // A whiteboard that shows this as a card is listed with the pages that link here.
        const board = page.kind === 'whiteboard'
        const paths = board ? whiteboardPaths.board : pagePaths.page
        return (
          <li key={page.id}>
            <Link
              to={paths(workspace.slug, project?.slug ?? '-', page.id)}
              className={cn(
                'flex h-8 items-center gap-2 rounded-sm px-2 text-sm',
                'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:bg-subtle',
              )}
            >
              <PageIcon
                kind={page.kind}
                icon={page.icon}
                className={cn(iconSm, 'text-fg-subtle')}
              />
              <span className={cn('min-w-0 truncate font-medium', !page.title && 'text-fg-muted')}>
                {page.title || (board ? tBoards('untitled') : t('untitled'))}
              </span>
              {project ? (
                <span className="min-w-0 truncate text-xs text-fg-subtle">{project.name}</span>
              ) : null}
              <span className="ml-auto shrink-0 text-xs text-fg-subtle tabular-nums">
                {timeAgo(page.updated_at, i18n.language)}
              </span>
            </Link>
          </li>
        )
      })}
    </ul>
  )
}
