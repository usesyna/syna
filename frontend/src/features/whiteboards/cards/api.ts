import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, unwrap } from '@/api/client'
import { whiteboardKeys } from '../api'

// Renames, levels and trashing by other people show without a reload, as on a page.
const REFRESH_MS = 20_000

export function fetchBoardCards(whiteboardId: string) {
  return unwrap(
    api.GET('/api/v1/whiteboards/{whiteboard_id}/cards', {
      params: { path: { whiteboard_id: whiteboardId } },
    }),
  )
}

/**
 * What each card of a board stands for, as this person may see it. Read again
 * when the window comes back, every little while, and after any change made in
 * the app (a rename, a trash, a restore, a level), which is when cards go stale.
 */
export function useBoardCards(whiteboardId: string, enabled = true) {
  const queryClient = useQueryClient()
  useEffect(() => {
    if (!enabled) return
    return queryClient.getMutationCache().subscribe((event) => {
      if (event.type === 'updated' && event.mutation.state.status === 'success') {
        void queryClient.invalidateQueries({ queryKey: whiteboardKeys.cards(whiteboardId) })
      }
    })
  }, [queryClient, whiteboardId, enabled])
  return useQuery({
    queryKey: whiteboardKeys.cards(whiteboardId),
    queryFn: () => fetchBoardCards(whiteboardId),
    enabled,
    refetchInterval: REFRESH_MS,
    refetchOnWindowFocus: true,
    staleTime: 5_000,
  })
}
