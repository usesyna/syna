import { api, unwrap } from '@/api/client'
import type { QueryClient } from '@tanstack/react-query'
import { pageSize } from '@/api/usePagedFeed'
import type { paths } from '@/api/schema'
import { waitForCellEdits } from '@/features/databases/api'

export function taskCountsQuery(
  userId: string,
  workspaceId: string | undefined,
  timeZone: string,
  today: string,
) {
  return {
    queryKey: ['tasks', userId, 'counts', workspaceId, timeZone, today],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      unwrap(
        api.GET('/api/v1/me/tasks/counts', {
          params: { query: { workspace_id: workspaceId, time_zone: timeZone } },
          signal,
        }),
      ),
    staleTime: 30_000,
    refetchInterval: 60_000,
  }
}

type TaskFeedFilters = Omit<
  NonNullable<paths['/api/v1/me/tasks/feed']['get']['parameters']['query']>,
  'cursor' | 'limit'
>

export function taskFeed(client: QueryClient, userId: string, params: TaskFeedFilters) {
  return {
    key: ['tasks', userId, 'rows', params],
    fetchPage: async (cursor: string | undefined, signal?: AbortSignal) => {
      await waitForCellEdits(
        client,
        signal,
        (row) =>
          (!params.database_id || params.database_id === row.database_id) &&
          (!params.project_id || params.project_id === row.project_id),
      )
      return unwrap(
        api.GET('/api/v1/me/tasks/feed', {
          params: { query: { ...params, cursor, limit: pageSize } },
          signal,
        }),
      )
    },
  }
}
