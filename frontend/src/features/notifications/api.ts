import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { InfiniteData, QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type CentreItem = Schemas['NotificationItem']
export type CentrePage = Schemas['NotificationList']
export type ReadFilter = Schemas['NotificationReadFilter']
export type Counts = Schemas['NotificationCounts']

export const notificationKeys = {
  all: ['notifications'] as const,
  centre: (workspaceId: string, unread: boolean) =>
    ['notifications', 'centre', workspaceId, unread] as const,
  counts: ['notifications', 'counts'] as const,
}

const PAGE = 30

/** The notifications of a workspace, newest first, loaded a page at a time. */
export function useNotificationCentre(workspaceId: string, unreadOnly: boolean, enabled = true) {
  return useInfiniteQuery({
    queryKey: notificationKeys.centre(workspaceId, unreadOnly),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/notifications', {
          params: {
            query: {
              workspace_id: workspaceId,
              unread: unreadOnly || undefined,
              before: pageParam ?? undefined,
              limit: PAGE,
            },
          },
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more ? (last.items.at(-1)?.id ?? undefined) : undefined),
    enabled,
    staleTime: 30_000,
  })
}

/** Unread notifications in total and per workspace, as the server counts them. */
export function useNotificationCounts() {
  return useQuery({
    queryKey: notificationKeys.counts,
    queryFn: () => unwrap(api.GET('/api/v1/notifications/counts')),
    staleTime: 60_000,
  })
}

/** Unread in one workspace, and in the others together. Null until the server answered. */
export function unreadSplit(
  counts: Counts | undefined,
  workspaceId: string,
): { here: number; elsewhere: number } | null {
  if (!counts) return null
  const here = counts.workspaces.find((item) => item.workspace_id === workspaceId)?.unread ?? 0
  return { here, elsewhere: Math.max(0, counts.total - here) }
}

function changeItems(
  queryClient: QueryClient,
  change: (item: CentreItem) => CentreItem,
  dropWhenRead = false,
) {
  queryClient.setQueriesData<InfiniteData<CentrePage>>(
    { queryKey: ['notifications', 'centre'] },
    (data) =>
      data && {
        ...data,
        pages: data.pages.map((page) => ({
          ...page,
          items: page.items.map(change).filter((item) => !(dropWhenRead && item.read_at)),
        })),
      },
  )
}

/** Marks one notification read or unread, at once on screen and then on the server. */
export function useSetRead() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, read }: { id: string; read: boolean }) =>
      unwrap(
        api.PATCH('/api/v1/notifications/{notification_id}', {
          params: { path: { notification_id: id } },
          body: { read },
        }),
      ),
    onMutate: ({ id, read }) => {
      const at = read ? new Date().toISOString() : null
      changeItems(queryClient, (item) => (item.id === id ? { ...item, read_at: at } : item))
    },
    onSettled: () => void queryClient.invalidateQueries({ queryKey: notificationKeys.all }),
  })
}

/** Marks everything a filter names as read: the whole workspace when it is empty. */
export function useMarkAllRead() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (filter: ReadFilter) =>
      unwrap(api.POST('/api/v1/notifications/read', { body: filter })),
    onMutate: () => {
      const at = new Date().toISOString()
      changeItems(queryClient, (item) => (item.read_at ? item : { ...item, read_at: at }))
    },
    onSettled: () => void queryClient.invalidateQueries({ queryKey: notificationKeys.all }),
  })
}

/** Refreshes the centre after an event or a gap in the stream. */
export function refreshNotifications(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: notificationKeys.all })
}
