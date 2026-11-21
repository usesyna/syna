import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useMemo } from 'react'
import { api, unwrap } from '@/api/client'
import { useMe, useMemberSomewhere } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { useCaptureInbox } from '@/features/capture/api'
import { useInboxVisibility } from './visibility'
import { entries } from './feed'

export function useInbox() {
  const me = useMe().data!
  const { hidden, hide, today } = useInboxVisibility(me.user.id)
  const enabled = useMemberSomewhere()
  const client = useQueryClient()
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
  const query = useQuery({
    queryKey: ['inbox', me.user.id, zone, today],
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/me/inbox', { params: { query: { time_zone: zone } }, signal })),
    enabled,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  })
  const captures = useCaptureInbox({ poll: true })
  const refresh = () => client.invalidateQueries({ queryKey: ['inbox', me.user.id] })
  useRealtime('notification.created', refresh)
  useRealtime('notification.read', refresh)
  const items = useMemo(
    () =>
      query.isSuccess && captures.isSuccess
        ? entries(query.data, captures.data, me.workspaces).filter((i) => !hidden[i.id])
        : [],
    [query.data, query.isSuccess, captures.data, captures.isSuccess, me.workspaces, hidden],
  )
  return {
    items,
    dueTasks: query.isSuccess ? query.data.tasks : [],
    hide,
    loading: query.isPending || captures.isPending,
    error: query.error ?? captures.error,
    retry: () => {
      void query.refetch()
      void captures.refetch()
    },
  }
}

export const InboxContext = createContext<ReturnType<typeof useInbox> | null>(null)
