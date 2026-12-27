import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type AccessRequest = Schemas['AccessRequestOut']
export type Answer = Schemas['LetRead'] | Schemas['AddToGroup'] | Schemas['Decline']

/** Asks who looks after what is at an address. The answer never says whether it is there. */
export function useAskForAccess() {
  return useMutation({
    mutationFn: (body: Schemas['AskForAccess']) =>
      unwrap(api.POST('/api/v1/access-requests', { body, parseAs: 'text' })),
  })
}

const keyOf = (id: string) => ['access-requests', id] as const

export function useAccessRequest(id: string) {
  return useQuery({
    queryKey: keyOf(id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/access-requests/{request_id}', { params: { path: { request_id: id } } }),
      ),
    retry: (count, error) => !isApiError(error, 404) && count < 2,
    staleTime: 0,
  })
}

export function useAnswer(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Answer) =>
      unwrap(
        api.POST('/api/v1/access-requests/{request_id}/answer', {
          params: { path: { request_id: id } },
          body,
        }),
      ),
    onSuccess: () => {
      for (const key of ['inbox', 'notifications', 'workspaces', 'projects'])
        void queryClient.invalidateQueries({ queryKey: [key] })
    },
  })
}
