import {
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, ApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useInstance } from '@/api/hooks'
import { settingsPaths } from '@/lib/paths'
import { inApp, openInBrowser } from '@/lib/server'

export type LinkedServer = Schemas['LinkedServerOut']
export type LinkedNode = Schemas['LinkedNode']
export type LinkedDatabase = Schemas['LinkedDatabase']
export type LinkedProperty = Schemas['LinkedProperty']
export type LinkedRow = Schemas['LinkedRow']
export type LinkedCell = Schemas['LinkedCell']
export type LinkedNotification = Schemas['LinkedNotification']

/*
 * What a linked server says lives under its own key and only in memory: forgetting the server
 * forgets all of it.
 */
export const linkedKeys = {
  servers: ['linked-servers'] as const,
  all: ['linked'] as const,
  of: (serverId: string) => ['linked', serverId] as const,
}

/** Asking again a server that is off only makes the page wait. */
const once = { retry: false } as const
const at = (serverId: string) => ({ server_id: serverId })

/** Whether this server lets people link others. */
export function useLinkingOn(): boolean {
  return useInstance().data?.capabilities.includes('linked_servers') ?? false
}

/** The person's servers; none, and nothing read from them, while linking is off here. */
export function useLinkedServers() {
  const on = useLinkingOn()
  const queryClient = useQueryClient()
  const servers = useQuery({
    queryKey: linkedKeys.servers,
    queryFn: () => unwrap(api.GET('/api/v1/linked-servers')),
    enabled: on,
  })
  useEffect(() => {
    if (on) return
    queryClient.removeQueries({ queryKey: linkedKeys.servers })
    queryClient.removeQueries({ queryKey: linkedKeys.all })
  }, [queryClient, on])
  // A query that is switched off still holds its last answer.
  return { ...servers, data: on ? servers.data : undefined, isError: on && servers.isError }
}

export function useLinkServer() {
  return useMutation({
    mutationFn: async (address: string) => {
      // The other server comes back to the address of this one: from the app, in the browser.
      if (inApp) return openInBrowser(settingsPaths.you('servers'))
      const { url } = await unwrap(api.POST('/api/v1/linked-servers', { body: { address } }))
      window.location.assign(url)
    },
  })
}

export function useUpdateServer(serverId: string) {
  const queryClient = useQueryClient()
  return async (body: Schemas['LinkedServerChange']) => {
    await unwrap(
      api.PATCH('/api/v1/linked-servers/{server_id}', { params: { path: at(serverId) }, body }),
    )
    await queryClient.invalidateQueries({ queryKey: linkedKeys.servers })
  }
}

export function useUnlinkServer() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (serverId: string) =>
      unwrap(api.DELETE('/api/v1/linked-servers/{server_id}', { params: { path: at(serverId) } })),
    onSuccess: (_, serverId) => {
      queryClient.removeQueries({ queryKey: linkedKeys.of(serverId) })
      return queryClient.invalidateQueries({ queryKey: linkedKeys.servers })
    },
  })
}

/** Asks the server how it is; what it offers may have changed. */
export function useCheckServer() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (serverId: string) =>
      unwrap(
        api.POST('/api/v1/linked-servers/{server_id}/check', { params: { path: at(serverId) } }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: linkedKeys.servers }),
  })
}

export function useLinkedWorkspaces(serverId: string) {
  return useQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'workspaces'],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/workspaces', {
          params: { path: at(serverId) },
        }),
      ),
  })
}

export function useLinkedWorkspace(serverId: string, workspaceId: string | undefined) {
  return useQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'workspace', workspaceId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/workspaces/{workspace_id}', {
          params: { path: { ...at(serverId), workspace_id: workspaceId! } },
        }),
      ),
    enabled: workspaceId !== undefined,
  })
}

export function useLinkedPages(serverId: string, projectId: string) {
  return useQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'pages', projectId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/projects/{project_id}/pages', {
          params: { path: { ...at(serverId), project_id: projectId } },
        }),
      ),
  })
}

export function useLinkedChildren(serverId: string, pageId: string, enabled: boolean) {
  return useQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'children', pageId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/pages/{page_id}/children', {
          params: { path: { ...at(serverId), page_id: pageId } },
        }),
      ),
    enabled,
  })
}

export function useLinkedPage(serverId: string, pageId: string) {
  return useQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'page', pageId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/pages/{page_id}', {
          params: { path: { ...at(serverId), page_id: pageId } },
        }),
      ),
  })
}

export function useLinkedDatabase(serverId: string, databaseId: string) {
  return useQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'database', databaseId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/databases/{database_id}', {
          params: { path: { ...at(serverId), database_id: databaseId } },
        }),
      ),
  })
}

const rowsKey = (serverId: string, databaseId: string) =>
  [...linkedKeys.of(serverId), 'rows', databaseId] as const

export function useLinkedRows(
  serverId: string,
  databaseId: string,
  { view, search, enabled }: { view?: string; search: string; enabled: boolean },
) {
  return useInfiniteQuery({
    ...once,
    queryKey: [...rowsKey(serverId, databaseId), view, search],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/databases/{database_id}/rows', {
          params: {
            path: { ...at(serverId), database_id: databaseId },
            query: { view_id: view, search: search || undefined, cursor: pageParam },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled,
  })
}

/** A row as it is now, asked for when a change to the version in hand was refused. */
export function useLinkedRowNow(serverId: string, row: LinkedRow, enabled: boolean) {
  return useQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'row', row.id, row.version],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/rows/{row_id}', {
          params: { path: { ...at(serverId), row_id: row.id } },
        }),
      ),
    enabled,
  })
}

export function useUpdateLinkedRow(serverId: string, row: LinkedRow) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (change: Pick<Schemas['LinkedRowUpdate'], 'title' | 'values'>) =>
      unwrap(
        api.PATCH('/api/v1/linked-servers/{server_id}/rows/{row_id}', {
          params: { path: { ...at(serverId), row_id: row.id } },
          body: { ...change, base_version: row.version },
        }),
      ),
    // Also after a refusal: somebody else changed it there.
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: rowsKey(serverId, row.database_id) }),
  })
}

export function useLinkedSearch(serverId: string, words: string) {
  return useInfiniteQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'search', words],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/search', {
          params: { path: at(serverId), query: { q: words, cursor: pageParam } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: words !== '',
  })
}

export function useLinkedNotifications(serverId: string) {
  return useInfiniteQuery({
    ...once,
    queryKey: [...linkedKeys.of(serverId), 'notifications'],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/linked-servers/{server_id}/notifications', {
          params: { path: at(serverId), query: { before: pageParam } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => (page.has_more ? page.items.at(-1)?.id : undefined),
  })
}

const COUNT_EVERY = 5 * 60_000

const countQuery = (serverId: string, enabled: boolean) => ({
  ...once,
  queryKey: [...linkedKeys.of(serverId), 'count'],
  queryFn: () =>
    unwrap(
      api.GET('/api/v1/linked-servers/{server_id}/notifications/count', {
        params: { path: at(serverId) },
      }),
    ),
  staleTime: 60_000,
  // Also after a failure: it may answer the next time.
  refetchInterval: COUNT_EVERY,
  enabled,
})

export const offers = (server: LinkedServer, ability: string) =>
  server.state === 'linked' && server.abilities.includes(ability)

/** Unread notifications of each server that has them, by its id. */
export function useLinkedCounts(servers: LinkedServer[]): Record<string, number> {
  return useQueries({
    queries: servers.map((server) => countQuery(server.id, offers(server, 'notifications'))),
    combine: (results) =>
      Object.fromEntries(
        results.map((result, index) => {
          const server = servers[index]!
          const current = offers(server, 'notifications') && result.isSuccess
          return [server.id, current ? result.data.total : 0]
        }),
      ),
  })
}

export function useReadLinkedNotifications(serverId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (notificationId: string | undefined) =>
      unwrap(
        api.POST('/api/v1/linked-servers/{server_id}/notifications/read', {
          params: { path: at(serverId) },
          body: { notification_id: notificationId },
        }),
      ),
    onSuccess: () =>
      Promise.all(
        ['notifications', 'count'].map((part) =>
          queryClient.invalidateQueries({ queryKey: [...linkedKeys.of(serverId), part] }),
        ),
      ),
  })
}

const TROUBLES = [
  'unreachable',
  'slow',
  'invalid',
  'blocked',
  'older',
  'newer',
  'not_accepting',
  'ended',
  'disabled',
  'host_not_allowed',
  'not_offered',
  'not_found',
  'too_many',
  'read_only',
  'address_invalid',
  'itself',
  'too_many_servers',
  'not_available',
  'expired',
  'denied',
] as const
export type Trouble = (typeof TROUBLES)[number] | 'gone' | 'changed' | 'refused' | 'here'

const known = (reason: string): Trouble | undefined =>
  TROUBLES.find((trouble) => trouble === reason)

/** What went wrong, for the words of a screen. `here`: not the other server but this one. */
export function troubleOf(error: unknown): Trouble {
  if (!(error instanceof ApiError) || !error.code?.startsWith('linked.')) return 'here'
  if (error.code === 'linked.refused') {
    if (error.status === 404) return 'gone'
    return error.status === 409 ? 'changed' : 'refused'
  }
  return known(error.code.slice('linked.'.length)) ?? 'refused'
}

/**
 * Whether what was read before may stay on screen, marked as such: that server is only away.
 * After any other answer nothing of before is shown.
 */
export const isAway = (error: unknown) =>
  ['unreachable', 'slow', 'too_many'].includes(troubleOf(error))

const OVER: Trouble[] = ['ended', 'disabled', 'host_not_allowed', 'not_found']

/** Learns from any answer that a link is over, and then forgets all that was read with it. */
export function useForgetWhenOver(server: LinkedServer) {
  const queryClient = useQueryClient()
  const over = server.state !== 'linked'
  useEffect(() => {
    if (over) queryClient.removeQueries({ queryKey: linkedKeys.of(server.id) })
  }, [queryClient, server.id, over])
  useEffect(
    () =>
      queryClient.getQueryCache().subscribe((event) => {
        if (event.type !== 'updated' || event.action.type !== 'error') return
        const [area, id] = event.query.queryKey
        if (area === 'linked' && id === server.id && OVER.includes(troubleOf(event.action.error)))
          void queryClient.invalidateQueries({ queryKey: linkedKeys.servers })
      }),
    [queryClient, server.id],
  )
}

/** The reason the address of the settings carries back from the other server. */
export function troubleNamed(reason: string): Trouble {
  return known(reason) ?? 'refused'
}
