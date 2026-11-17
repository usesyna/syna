import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Scheduled = Schemas['ScheduledOut']
export type ScheduledCreate = Schemas['ScheduledCreate']

export const scheduledKeys = {
  list: (workspaceId: string) => ['messaging', 'scheduled', workspaceId] as const,
}

/** The scheduled messages of the person in a workspace: waiting, failed and sent. */
export function useScheduled(workspaceId: string | undefined) {
  return useQuery({
    queryKey: scheduledKeys.list(workspaceId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/scheduled-messages', {
          params: { path: { workspace_id: workspaceId! } },
        }),
      ),
    enabled: Boolean(workspaceId),
    staleTime: 30_000,
  })
}

/** How many wait or need attention: what the sidebar shows next to "Scheduled". */
export function openCount(items: Scheduled[] | undefined): number {
  return items?.filter((item) => item.state !== 'sent').length ?? 0
}

export function useSchedule(conversationId: string, workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ScheduledCreate) =>
      unwrap(
        api.POST('/api/v1/conversations/{conversation_id}/scheduled-messages', {
          params: { path: { conversation_id: conversationId } },
          body,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: scheduledKeys.list(workspaceId) }),
  })
}

function useRefresh(workspaceId: string) {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: scheduledKeys.list(workspaceId) })
}

export function useUpdateScheduled(workspaceId: string) {
  const refresh = useRefresh(workspaceId)
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string } & Schemas['ScheduledUpdate']) =>
      unwrap(
        api.PATCH('/api/v1/scheduled-messages/{scheduled_id}', {
          params: { path: { scheduled_id: id } },
          body,
        }),
      ),
    onSettled: refresh,
  })
}

export function useSendNow(workspaceId: string) {
  const refresh = useRefresh(workspaceId)
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.POST('/api/v1/scheduled-messages/{scheduled_id}/send', {
          params: { path: { scheduled_id: id } },
        }),
      ),
    onSettled: refresh,
  })
}

export function useCancelScheduled(workspaceId: string) {
  const refresh = useRefresh(workspaceId)
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/scheduled-messages/{scheduled_id}', {
          params: { path: { scheduled_id: id } },
        }),
      ),
    onSettled: refresh,
  })
}
