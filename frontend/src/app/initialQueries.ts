import type { QueryClient } from '@tanstack/react-query'
import { matchPath } from 'react-router'
import { instanceQuery, meQuery, projectQuery } from '@/api/hooks'
import { conversationQueryOptions } from '@/features/conversations/api'
import { prefetchTimeline } from '@/features/conversations/view/useTimeline'
import { databaseQueryOptions, rowsQueryOptions } from '@/features/databases/api'
import { filterNeedsRepair } from '@/features/databases/model/filters'
import { viewConfig } from '@/features/databases/model/types'
import { querySpec } from '@/features/databases/model/viewState'
import { pageQueryOptions } from '@/features/pages/api'
import { whiteboardQueryOptions } from '@/features/whiteboards/api'

export function preloadInitialQueries(client: QueryClient, pathname: string, signedIn: boolean) {
  if (!pathname.startsWith('/share/')) void client.prefetchQuery(instanceQuery)
  if (!signedIn && pathname !== '/') return
  void client
    .fetchQuery(meQuery)
    .then(async (me) => {
      const page = matchPath('/w/:workspace/p/:project/pages/:pageId', pathname)?.params
      const board = matchPath(
        '/w/:workspace/p/:project/whiteboards/:whiteboardId',
        pathname,
      )?.params
      const channel = matchPath('/w/:workspace/c/:conversationId/*', pathname)?.params
      const workspace = me?.workspaces.find(
        (item) => item.slug === (page ?? board ?? channel)?.workspace,
      )
      if (!workspace) return
      if (page?.pageId && workspace.role !== 'guest') {
        void client.prefetchQuery(projectQuery(workspace.id))
        const detail = await client.fetchQuery(pageQueryOptions(page.pageId))
        if (detail.kind === 'database' && !detail.trashed_at) {
          const database = await client.fetchQuery(databaseQueryOptions(detail.id))
          const view = database.views[0]
          if (view?.layout === 'table' && !window.location.search && !database.trashed_at) {
            const config = viewConfig(view)
            const spec = querySpec(
              config,
              database.properties,
              '',
              view.id,
              view.filter_revision,
              filterNeedsRepair(config.filter),
            )
            void client.prefetchInfiniteQuery(
              rowsQueryOptions(client, database.id, spec, {
                pageSize: spec.group_by ? 1 : undefined,
              }),
            )
          }
        }
      } else if (board?.whiteboardId && workspace.role !== 'guest') {
        void client.prefetchQuery(projectQuery(workspace.id))
        void client.prefetchQuery(whiteboardQueryOptions(board.whiteboardId))
      } else if (channel?.conversationId) {
        const detail = await client.fetchQuery(conversationQueryOptions(channel.conversationId))
        if (detail.workspace_id === workspace.id) prefetchTimeline(client, detail.id)
      }
    })
    .catch(() => {
      // Route observers present errors through their normal loading states.
    })
}
