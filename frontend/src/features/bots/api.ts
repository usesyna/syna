import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Bot = Schemas['BotOut']

export const botKeys = {
  list: (workspaceId: string) => ['bots', 'list', workspaceId] as const,
}

/** The bots of a workspace, active or not: every member sees who they are. */
export function useBots(workspaceId: string | undefined) {
  return useQuery({
    queryKey: botKeys.list(workspaceId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/bots', {
          params: { path: { workspace_id: workspaceId! } },
        }),
      ),
    enabled: Boolean(workspaceId),
    staleTime: 5 * 60_000,
    // A guest may not list them: names then fall back to the plain label.
    retry: false,
  })
}
