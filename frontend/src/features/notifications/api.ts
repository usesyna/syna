import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { InfiniteData, QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useHomeLoading } from '@/features/home/loading'

export type CentreItem = Schemas['NotificationItem']
export type CentrePage = Schemas['NotificationList']
export type ReadFilter = Schemas['NotificationReadFilter']
export type Counts = Schemas['NotificationCounts']

export const notificationKeys = {
  all: ['notifications'] as const,
  centre: (workspaceId: string | null, unread: boolean) =>
    ['notifications', 'centre', workspaceId, unread] as const,
  counts: ['notifications', 'counts'] as const,
}

const PAGE = 30

/** The notifications of a workspace, or of all of them for null, newest first, a page at a time. */
export function useNotificationCentre(
  workspaceId: string | null,
  unreadOnly: boolean,
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: notificationKeys.centre(workspaceId, unreadOnly),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/notifications', {
          params: {
            query: {
              workspace_id: workspaceId ?? undefined,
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
  const waits = useHomeLoading()
  return useQuery({
    queryKey: notificationKeys.counts,
    queryFn: () => unwrap(api.GET('/api/v1/notifications/counts')),
    enabled: !waits,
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

// --- Settings and devices ---------------------------------------------------

export type Settings = Schemas['NotificationSettingsOut']
export type SettingsChange = Schemas['NotificationSettingsUpdate']
export type Device = Schemas['SubscriptionOut']

export const settingsKeys = {
  settings: ['notifications', 'settings'] as const,
  devices: ['notifications', 'push', 'devices'] as const,
}

export function useNotificationSettings() {
  return useQuery({
    queryKey: settingsKeys.settings,
    queryFn: () => unwrap(api.GET('/api/v1/notifications/settings')),
  })
}

/** Changes settings, optionally showing the change before the server confirms it. */
export function useUpdateSettings({ optimistic = true } = {}) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (change: SettingsChange) =>
      unwrap(api.PATCH('/api/v1/notifications/settings', { body: change, keepalive: true })),
    onMutate: async (change) => {
      await queryClient.cancelQueries({ queryKey: settingsKeys.settings })
      if (!optimistic) return
      const before = queryClient.getQueryData<Settings>(settingsKeys.settings)
      if (before) {
        const next = { ...before } as Record<string, unknown>
        for (const [key, value] of Object.entries(change)) {
          if (value !== undefined) next[key] = value
        }
        queryClient.setQueryData(settingsKeys.settings, next)
      }
      return { before }
    },
    onError: (_error, _change, context) => {
      if (context?.before) queryClient.setQueryData(settingsKeys.settings, context.before)
    },
    onSuccess: (settings) => queryClient.setQueryData(settingsKeys.settings, settings),
  })
}

export const listDevices = () => unwrap(api.GET('/api/v1/notifications/push/subscriptions'))

/** The devices of the person that receive push notifications, as the server knows them. */
export function useDevices(enabled = true) {
  return useQuery({
    queryKey: settingsKeys.devices,
    queryFn: listDevices,
    enabled,
    // The server drops a device when its session ends: look again on every visit.
    staleTime: 0,
  })
}

export function useRemoveDevice() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/notifications/push/subscriptions/{subscription_id}', {
          params: { path: { subscription_id: id } },
        }),
      ),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: settingsKeys.devices }),
  })
}

export function useTestDevice() {
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.POST('/api/v1/notifications/push/subscriptions/{subscription_id}/test', {
          params: { path: { subscription_id: id } },
        }),
      ),
  })
}

export function registerDevice(body: Schemas['SubscriptionCreate']) {
  return unwrap(api.POST('/api/v1/notifications/push/subscriptions', { body }))
}
