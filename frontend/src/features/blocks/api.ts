import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useRealtime } from '@/api/RealtimeProvider'

export type BlockedPerson = Schemas['BlockedPerson']

export const blockKeys = { list: ['blocks'] as const }

/** The people the signed-in person blocked. */
export function useBlocks() {
  return useQuery({
    queryKey: blockKeys.list,
    queryFn: () => unwrap(api.GET('/api/v1/me/blocks')),
    staleTime: 5 * 60_000,
  })
}

/** Whether the person blocked somebody: what that one writes is folded for them. */
export function useIsBlocked(): (userId: string | null | undefined) => boolean {
  const blocks = useBlocks().data
  return useMemo(() => {
    const ids = new Set(blocks?.map((person) => person.user_id))
    return (userId) => Boolean(userId && ids.has(userId))
  }, [blocks])
}

export function useSetBlocked() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ userId, blocked }: { userId: string; blocked: boolean }) => {
      const params = { params: { path: { user_id: userId } } }
      return unwrap(
        blocked
          ? api.PUT('/api/v1/me/blocks/{user_id}', params)
          : api.DELETE('/api/v1/me/blocks/{user_id}', params),
      )
    },
    onSuccess: () => {
      // Blocking also marks as read what was waiting from them.
      for (const key of ['notifications', 'inbox'])
        void queryClient.invalidateQueries({ queryKey: [key] })
      return queryClient.invalidateQueries({ queryKey: blockKeys.list })
    },
  })
}

/** Keeps the list current when the person blocks somebody in another window or on the phone. */
export function useLiveBlocks() {
  const queryClient = useQueryClient()
  useRealtime('blocks.changed', () => {
    void queryClient.invalidateQueries({ queryKey: blockKeys.list })
  })
}
