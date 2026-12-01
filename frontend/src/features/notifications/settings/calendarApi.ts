import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { Client } from 'openapi-fetch'
import { api, unwrap } from '@/api/client'
import type { paths } from '@/api/schema'

interface FeedState {
  active: boolean
  url: string | null
  generation: string | null
}

const path = '/api/v1/me/calendar'
const regeneratePath = '/api/v1/me/calendar/regenerate'
type FeedResponse = { content: { 'application/json': FeedState } }
type Operation<Status extends number = 200> = { responses: Record<Status, FeedResponse> }
const client = api as Client<
  paths & {
    [path]: { get: Operation; post: Operation<201>; delete: Operation }
    [regeneratePath]: { post: Operation }
  }
>

const key = ['notifications', 'calendar'] as const
export type CalendarAction = 'create' | 'regenerate' | 'revoke'

export function useCalendarFeed() {
  return useQuery({
    queryKey: key,
    queryFn: () => unwrap(client.GET(path)),
    staleTime: 0,
    refetchOnWindowFocus: true,
  })
}

export function useChangeCalendar() {
  const queryClient = useQueryClient()
  return useMutation({
    gcTime: 0,
    mutationFn: (action: CalendarAction) => {
      if (action === 'create') return unwrap(client.POST(path))
      if (action === 'regenerate') return unwrap(client.POST(regeneratePath))
      return unwrap(client.DELETE(path))
    },
    onSuccess: ({ active, generation }) =>
      queryClient.setQueryData(key, { active, url: null, generation }),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: key }),
  })
}
