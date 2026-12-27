import type { QueryClient } from '@tanstack/react-query'
import { matchPath } from 'react-router'
import { instanceQuery, meQuery, projectQuery } from '@/api/hooks'
import { firstFeedPage } from '@/api/usePagedFeed'
import { prefetchTimeline } from '@/features/conversations/view/useTimeline'
import { databaseQueryOptions, rowsQueryOptions } from '@/features/databases/api'
import { filterNeedsRepair } from '@/features/databases/model/filters'
import { viewConfig } from '@/features/databases/model/types'
import { querySpec } from '@/features/databases/model/viewState'
import { homeFeedQuery } from '@/features/home/api'
import { localDay } from '@/features/home/feed'
import { pageQueryOptions } from '@/features/pages/api'
import { landingWorkspace } from '@/features/shell/landing'
import { readSoloSidebar } from '@/features/shell/sidebarPreference'
import { sidebarSectionQuery } from '@/features/sidebar/navigation'
import { taskCountsQuery, taskFeed } from '@/features/tasks/api'
import { publicSiteQuery } from '@/features/sites/api'
import { whiteboardQueryOptions } from '@/features/whiteboards/api'

export function preloadInitialQueries(client: QueryClient, pathname: string, signedIn: boolean) {
  const site = matchPath('/s/:slug/:item?', pathname)?.params
  if (site?.slug) {
    // Let the anonymous data and route code load together on a direct visit.
    void client.prefetchQuery(publicSiteQuery(site.slug, site.item))
    return
  }
  if (!pathname.startsWith('/share/')) void client.prefetchQuery(instanceQuery)
  if (!signedIn && pathname !== '/') return
  void client
    .fetchQuery(meQuery)
    .then(async (me) => {
      const message =
        matchPath('/messages/:conversationId', pathname)?.params.conversationId ??
        matchPath('/w/:workspace/c/:conversationId/*', pathname)?.params.conversationId
      if (me && message && /^[0-9a-f-]{36}$/i.test(message)) {
        prefetchTimeline(client, message)
        return
      }
      const slug = matchPath('/w/:workspace/*', pathname)?.params.workspace
      // The root address leads to the home of a workspace.
      const landing = pathname === '/' && me ? landingWorkspace(me.workspaces) : undefined
      const workspace = landing ?? me?.workspaces.find((item) => item.slug === slug)
      if (!me || !workspace) return
      const home = landing ?? matchPath('/w/:workspace', pathname)
      const tasks = matchPath('/w/:workspace/tasks', pathname)
      const page = matchPath('/w/:workspace/p/:project/pages/:pageId', pathname)?.params
      const board = matchPath(
        '/w/:workspace/p/:project/whiteboards/:whiteboardId',
        pathname,
      )?.params
      if ((home || tasks) && workspace.role !== 'guest') {
        const userId = me.user.id
        const scope = readSoloSidebar(userId) ? workspace.id : undefined
        if (home) {
          // The briefing of every workspace waits for the one in view: Home asks for it then.
          void client.prefetchQuery(homeFeedQuery(userId, scope))
          void client.prefetchQuery(sidebarSectionQuery('navigation', userId, scope))
        } else {
          const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone
          const feed = taskFeed(client, userId, { workspace_id: scope, time_zone: timeZone })
          void client.prefetchQuery(taskCountsQuery(userId, scope, timeZone, localDay(new Date())))
          void client.prefetchQuery(firstFeedPage(feed.key, feed.fetchPage))
        }
      } else if (page?.pageId && workspace.role !== 'guest') {
        void client.prefetchQuery(projectQuery(workspace.id))
        // Startup still needs the result if the route observer briefly unmounts.
        const detail = await client.fetchQuery(pageQueryOptions(page.pageId, { prefetch: true }))
        if (detail.kind === 'database' && !detail.trashed_at) {
          // The page and database share a URL shape. Start the view code as soon as
          // the page metadata identifies a database, alongside its data requests.
          void import('@/features/databases/DatabaseScreen').catch(() => {})
          const database = await client.fetchQuery(
            databaseQueryOptions(detail.id, { prefetch: true }),
          )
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
      }
    })
    .catch(() => {
      // Route observers present errors through their normal loading states.
    })
}
