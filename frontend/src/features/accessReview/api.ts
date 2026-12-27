import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Reviews = Schemas['ReviewsOut']
export type Months = Schemas['ReviewSchedule']['months']
export type ReviewList = Schemas['ReviewList']
export type ReviewPerson = Schemas['ReviewPerson']

const reviewsKey = (workspaceId: string) => ['access-reviews', workspaceId] as const
const mineKey = (workspaceId: string) => [...reviewsKey(workspaceId), 'mine'] as const

/** How often the accesses are checked and how the last reviews went: of the owners. */
export function useReviews(workspaceId: string) {
  return useQuery({
    queryKey: [...reviewsKey(workspaceId), 'all'],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/access-reviews', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
}

/** The lists of the open review that wait for the person, or that they answered. */
export function useReviewToAnswer(workspaceId: string) {
  return useQuery({
    queryKey: mineKey(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/access-reviews/mine', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    staleTime: 0,
  })
}

export function useSchedule(workspaceId: string) {
  const queryClient = useQueryClient()
  return async (months: Months) => {
    await unwrap(
      api.PUT('/api/v1/workspaces/{workspace_id}/access-reviews/schedule', {
        params: { path: { workspace_id: workspaceId } },
        body: { months },
      }),
    )
    await queryClient.invalidateQueries({ queryKey: reviewsKey(workspaceId) })
  }
}

export function useStart(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/access-reviews', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: reviewsKey(workspaceId) }),
  })
}

export function useAnswerFor(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, answer }: { id: string; answer: 'keep' | 'remove' }) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/access-reviews/entries/{entry_id}', {
          params: { path: { workspace_id: workspaceId, entry_id: id } },
          body: { answer },
        }),
      ),
    onSettled: async () => {
      for (const key of ['inbox', 'notifications', 'workspaces', 'projects'])
        void queryClient.invalidateQueries({ queryKey: [key] })
      await queryClient.invalidateQueries({ queryKey: reviewsKey(workspaceId) })
    },
  })
}

export const fileOf = (workspaceId: string, reviewId: string) =>
  `/api/v1/workspaces/${workspaceId}/access-reviews/${reviewId}/file`
