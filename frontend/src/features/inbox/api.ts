import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext } from 'react'
import { api, unwrap } from '@/api/client'
import { useMe, useMemberSomewhere } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { useInboxVisibility } from './visibility'
import { entries } from './feed'

export function useInbox(workspaceId: string | undefined, open: boolean) {
  const me = useMe().data!
  const { hidden, hide, today } = useInboxVisibility(me.user.id)
  const enabled = useMemberSomewhere()
  const client = useQueryClient()
  const params = {
    workspace_id: workspaceId,
    time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  }
  const key = ['inbox', me.user.id]
  const query = useInfiniteQuery({
    queryKey: [...key, 'feed', params, today],
    queryFn: ({ signal, pageParam }) =>
      unwrap(
        api.GET('/api/v1/me/inbox', {
          params: { query: { ...params, offset: pageParam, limit: 50 } },
          signal,
        }),
      ),
    initialPageParam: 0,
    getNextPageParam: (page, _, offset) => (page.has_more ? offset + 50 : undefined),
    enabled: enabled && open,
    refetchInterval: 60_000,
  })
  const hiddenIds = Object.keys(hidden)
  const counts = useQuery({
    queryKey: [...key, 'counts', params.time_zone, today, hiddenIds],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/me/inbox/counts', {
          params: { query: { time_zone: params.time_zone, hidden: hiddenIds } },
          signal,
        }),
      ),
    enabled,
    refetchInterval: 60_000,
  })
  const refresh = () => client.invalidateQueries({ queryKey: key })
  useRealtime('notification.created', refresh)
  useRealtime('notification.read', refresh)
  const items =
    query.data?.pages.flatMap((page) =>
      entries(page, page.captures ?? [], me.workspaces).filter((i) => !hidden[i.id]),
    ) ?? []
  return {
    items,
    counts: counts.data ?? [],
    hide,
    loading: query.isPending,
    error: query.error,
    retry: () => void query.refetch(),
    loadMore:
      query.hasNextPage && !query.isFetchingNextPage ? () => void query.fetchNextPage() : undefined,
  }
}

export const InboxContext = createContext<ReturnType<typeof useInbox> | null>(null)
