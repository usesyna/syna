import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Reviews = Schemas['ReviewsOut']
export type Months = Schemas['ReviewSchedule']['months']
export type ReviewList = Schemas['ReviewList']
export type ReviewPerson = Schemas['ReviewPerson']

const reviewsKey = (workspaceId: string) => ['access-reviews', workspaceId] as const
const allKey = (workspaceId: string) => [...reviewsKey(workspaceId), 'all'] as const
const mineKey = (workspaceId: string) => [...reviewsKey(workspaceId), 'mine'] as const

/** How often the accesses are checked and how the last reviews went: of the owners. */
export function useReviews(workspaceId: string) {
  return useQuery({
    queryKey: allKey(workspaceId),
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

type Mine = Schemas['ReviewToAnswer']
type Answer = { id: string; answer: 'keep' | 'remove'; by?: string }

/** The lists once a person is answered for, without waiting for them all to be read again. */
const answeredIn = (review: Mine, { id, answer, by }: Answer): Mine => ({
  ...review,
  lists: review.lists.map((list) => {
    if (!list.people.some((person) => person.id === id)) return list
    const gone = answer === 'remove' && { is_there: false, can_answer: false, can_remove: false }
    const people = list.people.map((person) =>
      person.id === id
        ? { ...person, answer, answered_by: by ?? null, is_yours: false, ...gone }
        : person,
    )
    return {
      ...list,
      people,
      is_yours: people.some((person) => person.is_yours),
      waiting_for: people.some((person) => person.is_there && person.answer === null)
        ? list.waiting_for
        : [],
    }
  }),
})

export function useAnswerFor(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, answer }: Answer) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/access-reviews/entries/{entry_id}', {
          params: { path: { workspace_id: workspaceId, entry_id: id } },
          body: { answer },
        }),
      ),
    onSuccess: async (_, given) => {
      // A refresh already under way would bring back what was there before.
      await queryClient.cancelQueries({ queryKey: mineKey(workspaceId) })
      queryClient.setQueryData<Mine>(
        mineKey(workspaceId),
        (review) => review && answeredIn(review, given),
      )
      const lists = queryClient.getQueryData<Mine>(mineKey(workspaceId))?.lists ?? []
      const left = lists.some((list) =>
        list.people.some((person) => person.is_there && person.answer === null),
      )
      // A removal can change who answers for the others, and the last answer ends the review.
      if (given.answer === 'remove' || !left)
        void queryClient.invalidateQueries({ queryKey: mineKey(workspaceId) })
      const changed = given.answer === 'remove' ? ['workspaces', 'projects'] : []
      for (const key of ['inbox', 'notifications', ...changed])
        void queryClient.invalidateQueries({ queryKey: [key] })
      void queryClient.invalidateQueries({ queryKey: allKey(workspaceId) })
    },
    onError: () => queryClient.invalidateQueries({ queryKey: mineKey(workspaceId) }),
  })
}

export const fileOf = (workspaceId: string, reviewId: string) =>
  `/api/v1/workspaces/${workspaceId}/access-reviews/${reviewId}/file`
