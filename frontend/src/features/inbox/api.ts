import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useState } from 'react'
import { useMatch } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useMe, useMemberSomewhere } from '@/api/hooks'
import { useRealtime, useRealtimeStatus } from '@/api/RealtimeProvider'
import { useInboxVisibility } from './visibility'
import { entries, type Kind } from './feed'
import { pageSize, usePagedFeed } from '@/api/usePagedFeed'

export function useInbox(workspaceId: string | undefined) {
  const open = Boolean(useMatch('/w/:slug/inbox'))
  const me = useMe().data!
  const { hidden, hide, today } = useInboxVisibility(me.user.id)
  const enabled = useMemberSomewhere()
  const refetchInterval = useRealtimeStatus() === 'open' ? false : 60_000
  const client = useQueryClient()
  const [tab, setTab] = useState<Kind | 'all'>('all')
  const hiddenIds = Object.keys(hidden).sort()
  const params = {
    workspace_id: workspaceId,
    time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    hidden: hiddenIds,
    kind: tab === 'all' ? undefined : tab,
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
    { enabled: enabled && open, refetchInterval, refetchOnWindowFocus: true },
  )
  const counts = useQuery({
    queryKey: [...key, 'counts', params.time_zone, today, hiddenIds],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/me/inbox/counts', {
          params: { query: { time_zone: params.time_zone, hidden: hiddenIds } },
        }),
      ),
    enabled,
    refetchInterval,
    refetchOnWindowFocus: true,
  })
  const refresh = () => {
    void client.invalidateQueries({ queryKey: [...key, 'counts'] })
    void client.invalidateQueries({ queryKey: [...feedKey, 0], exact: true })
  }
  useRealtime('notification.created', refresh)
  useRealtime('notification.read', refresh)
  useRealtime('notification.invalidated', refresh)
  const items = query.pages.flatMap((page) => entries(page, page.captures ?? [], me.workspaces))
  return {
    items,
    tab,
    setTab,
    counts: counts.data ?? [],
    hide,
    loading: query.loading,
    error: query.error,
    retry: query.retry,
    loadMore: query.loadMore,
  }
}

export const InboxContext = createContext<ReturnType<typeof useInbox> | null>(null)
