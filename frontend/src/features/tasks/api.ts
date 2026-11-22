import { api, unwrap } from '@/api/client'
import { pageSize } from '@/api/usePagedFeed'
import type { paths } from '@/api/schema'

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

export function taskFeed(userId: string, params: TaskFeedFilters) {
  return {
    key: ['tasks', userId, 'rows', params],
    fetchPage: (cursor: string | undefined, signal?: AbortSignal) =>
      unwrap(
        api.GET('/api/v1/me/tasks/feed', {
          params: { query: { ...params, cursor, limit: pageSize } },
          signal,
        }),
      ),
  }
}
