import { useQuery } from '@tanstack/react-query'
import type { UseQueryResult } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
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
import { PageLinkRow } from './PageLinkRow'
import { pagePaths } from './paths'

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
  const { t } = useTranslation('pages')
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
            <PageLinkRow
              to={paths(workspace.slug, project?.slug ?? '-', page.id)}
              icon={
                <PageIcon
                  kind={page.kind}
                  icon={page.icon}
                  className={cn(iconSm, 'text-fg-subtle')}
                />
              }
              title={page.title || (board ? tBoards('untitled') : t('untitled'))}
              untitled={!page.title}
              place={project?.name}
              updatedAt={page.updated_at}
            />
          </li>
        )
      })}
    </ul>
  )
}
