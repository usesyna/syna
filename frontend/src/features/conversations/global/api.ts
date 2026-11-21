import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type GlobalThread = Schemas['GlobalThread']
export type GlobalRow = Schemas['GlobalConversationRow']
export type CommonWorkspace = Schemas['CommonWorkspace']
export type MessageKind = 'all' | 'direct' | 'channel'

export const globalKeys = {
  all: ['global-messages'] as const,
  lists: ['global-messages', 'list'] as const,
  threads: ['global-messages', 'thread'] as const,
  thread: (id: string) => ['global-messages', 'thread', id] as const,
  timelines: ['global-messages', 'timeline'] as const,
  timeline: (id: string, sources: string) => ['global-messages', 'timeline', id, sources] as const,
  pins: (id: string) => ['global-messages', 'pins', id] as const,
  people: ['global-messages', 'people'] as const,
}

type Filters = {
  kind?: MessageKind
  workspace_id?: string
  unread_only?: boolean
  sidebar?: boolean
  q?: string
}

export function useGlobalConversations(filters: Filters) {
  return useInfiniteQuery({
    queryKey: [...globalKeys.lists, filters],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/global-messages/conversations', {
          params: { query: { ...filters, cursor: pageParam } },
          signal,
        }),
      ),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: 60_000,
  })
}

export function fetchGlobalThread(id: string, signal?: AbortSignal) {
  return unwrap(
    api.GET('/api/v1/global-messages/conversations/{conversation_id}', {
      params: { path: { conversation_id: id } },
      signal,
    }),
  )
}

export function useGlobalThread(id: string | undefined) {
  return useQuery({
    queryKey: globalKeys.thread(id ?? ''),
    enabled: Boolean(id),
    queryFn: ({ signal }) => fetchGlobalThread(id!, signal),
  })
}

export function useCommonWorkspaces(personId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: [...globalKeys.people, personId],
    enabled: Boolean(personId) && enabled,
    staleTime: 60_000,
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/global-messages/people/{person_id}/workspaces-in-common', {
          params: { path: { person_id: personId! } },
          signal,
        }),
      ),
  })
}

export function openGlobalDirect(workspaceId: string, userIds: string[]) {
  return unwrap(
    api.POST('/api/v1/global-messages/direct', {
      body: { user_ids: userIds, current_workspace_id: workspaceId },
    }),
  )
}

export function fetchGlobalMessages(
  id: string,
  anchor: { before?: string; after?: string; around?: string } = {},
) {
  return unwrap(
    api.GET('/api/v1/global-messages/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: id }, query: anchor },
    }),
  )
}

export function postGlobalMessage(id: string, body: Schemas['MessageCreate']) {
  return unwrap(
    api.POST('/api/v1/global-messages/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: id } },
      body,
    }),
  )
}

export function readGlobalMessages(id: string, positions: Record<string, number>) {
  return api.PUT('/api/v1/global-messages/conversations/{conversation_id}/read', {
    params: { path: { conversation_id: id } },
    body: { positions },
  })
}

export function useGlobalPreferences(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['PreferencesUpdate']) =>
      unwrap(
        api.PATCH('/api/v1/global-messages/conversations/{conversation_id}/preferences', {
          params: { path: { conversation_id: id } },
          body,
        }),
      ),
    onSuccess: (thread) => client.setQueryData(globalKeys.thread(id), thread),
  })
}
