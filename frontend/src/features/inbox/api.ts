import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useMemo, useState } from 'react'
import { useMatch } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useMe, useMemberSomewhere } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { useHomeLoading } from '@/features/home/loading'
import { isRoutingQuery } from '@/features/sources/api'
import { useInboxVisibility } from './visibility'
import { entries, type Kind } from './feed'
import { pageSize, usePagedFeed } from '@/api/usePagedFeed'

const timeZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone
const noCounts: NonNullable<ReturnType<typeof useCounts>['data']> = []
// Captures from another session do not emit Inbox events.
const inboxPollMs = 60_000

function useCounts(
  userId: string,
  hidden: string[],
  today: string,
  enabled: boolean,
  refetchInterval: number | false,
) {
  const time_zone = timeZone()
  const waits = useHomeLoading()
  return useQuery({
    queryKey: ['inbox', userId, 'counts', time_zone, today, hidden],
    queryFn: () =>
      unwrap(api.GET('/api/v1/me/inbox/counts', { params: { query: { time_zone, hidden } } })),
    enabled: enabled && !waits,
    staleTime: 15_000,
    refetchInterval,
    refetchOnWindowFocus: true,
  })
}

/** The shell only observes counts. Feed changes belong to the Inbox outlet. */
export function useInboxCounts() {
  // Nobody for a moment, when the session ends under the shell.
  const userId = useMe().data?.user.id ?? ''
  const { hidden, today } = useInboxVisibility(userId)
  const enabled = useMemberSomewhere() && userId !== ''
  return useCounts(userId, Object.keys(hidden).sort(), today, enabled, inboxPollMs).data ?? noCounts
}

export function useInbox(workspaceId: string | undefined) {
  const open = Boolean(useMatch('/w/:slug/inbox'))
  const me = useMe().data!
  const { hidden, hide, today } = useInboxVisibility(me.user.id)
  const enabled = useMemberSomewhere()
  const client = useQueryClient()
  // "sort" lists only routing decisions, which are not part of the feed.
  const [tab, setTab] = useState<Kind | 'all' | 'sort'>('all')
  const feedTab = tab !== 'sort'
  const hiddenIds = Object.keys(hidden).sort()
  const params = {
    workspace_id: workspaceId,
    time_zone: timeZone(),
    hidden: hiddenIds,
    kind: tab === 'all' || tab === 'sort' ? undefined : tab,
  }
  const key = ['inbox', me.user.id]
  const feedKey = [...key, 'feed', params, today]
  const query = usePagedFeed(
    feedKey,
    (cursor, signal) =>
      unwrap(
        api.GET('/api/v1/me/inbox', {
          params: { query: { ...params, cursor, limit: pageSize } },
          signal,
        }),
      ),
    {
      enabled: enabled && open && feedTab,
      refetchInterval: inboxPollMs,
      refetchOnWindowFocus: true,
    },
  )
  const counts = useCounts(me.user.id, hiddenIds, today, enabled, false)
  const refresh = () => {
    void client.invalidateQueries({ queryKey: [...key, 'counts'] })
    void client.invalidateQueries({
      queryKey: [...key, 'feed'],
      predicate: ({ queryKey }) => queryKey.at(-1) === 0,
    })
  }
  useRealtime('notification.created', refresh)
  useRealtime('notification.read', refresh)
  useRealtime('notification.invalidated', refresh)
  // Content that only changed is read again in place; a revocation drops what was shown,
  // with what waits for a routing decision, which is cached with the sources.
  useRealtime<{ revoked?: boolean }>('access.changed', ({ revoked }) => {
    if (revoked === false) {
      refresh()
      void client.invalidateQueries({ predicate: isRoutingQuery })
      return
    }
    void client.resetQueries({ queryKey: key })
    void client.resetQueries({ predicate: isRoutingQuery })
  })
  const items = useMemo(
    () =>
      feedTab
        ? query.pages.flatMap((page) => entries(page, page.captures ?? [], me.workspaces))
        : [],
    [query.pages, me.workspaces, feedTab],
  )
  return {
    items,
    tab,
    setTab,
    counts: counts.isError ? undefined : counts.data,
    countsError: counts.error,
    retryCounts: () => void counts.refetch(),
    hide,
    loading: feedTab && query.loading,
    error: feedTab ? query.error : null,
    retry: query.retry,
    loadMore: feedTab ? query.loadMore : undefined,
  }
}

export const InboxContext = createContext<ReturnType<typeof useInbox> | null>(null)
