import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryFunctionContext } from '@tanstack/react-query'
import { api, ApiError, isApiError, unwrap } from '@/api/client'
import { recordSnapshot, withSnapshot } from '@/api/realtimeSnapshot'
import type { Attachment, Message } from '../api'
import type { Schemas } from '@/api/client'

export type GlobalThread = Schemas['GlobalThread']
export type GlobalRow = Schemas['GlobalConversationRow']
export type GlobalConversationPage = Schemas['GlobalConversationPage'] & {
  realtimeSnapshot?: string
}
type GlobalMessagePage = Schemas['GlobalMessagePage'] & {
  items: Message[]
  realtimeSnapshot?: string
}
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
    // Keep an in-flight page available while the shell remounts its sidebar.
    queryFn: (context) =>
      withSnapshot<GlobalConversationPage>(
        api.GET('/api/v1/global-messages/conversations', {
          params: { query: { ...filters, cursor: context.pageParam } },
          signal: filters.sidebar ? undefined : context.signal,
        }),
        (page, realtimeSnapshot) => ({ ...page, realtimeSnapshot }),
      ),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: 60_000,
  })
}

export function fetchGlobalThread(
  id: string,
  signal?: AbortSignal,
  onResponse?: (response: Response) => void,
) {
  return unwrap(
    api.GET('/api/v1/global-messages/conversations/{conversation_id}', {
      params: { path: { conversation_id: id } },
      signal,
    }),
    onResponse,
  )
}

/** The message a conversation opens at to be read from a moment on. */
export async function findMessageAt(id: string, moment: Date) {
  const found = await unwrap(
    api.GET('/api/v1/global-messages/conversations/{conversation_id}/message-at', {
      params: { path: { conversation_id: id }, query: { moment: moment.toISOString() } },
    }),
  )
  return found.message_id
}

export function globalThreadQuery(id: string, { prefetch = false } = {}) {
  const queryKey = globalKeys.thread(id)
  return {
    queryKey,
    queryFn: (context: QueryFunctionContext<typeof queryKey>) => {
      const signal = prefetch ? undefined : context.signal
      return fetchGlobalThread(id, signal, recordSnapshot(context, signal))
    },
    staleTime: 60_000,
  }
}

export function useGlobalThread(id: string | undefined) {
  return useQuery({ ...globalThreadQuery(id ?? ''), enabled: Boolean(id) })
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

export function openGlobalDirect(
  workspaceId: string,
  userIds: string[],
  requireCurrentWorkspace = false,
) {
  return unwrap(
    api.POST('/api/v1/global-messages/direct', {
      body: {
        user_ids: userIds,
        current_workspace_id: workspaceId,
        require_current_workspace: requireCurrentWorkspace,
      },
    }),
  )
}

export function fetchGlobalMessages(
  id: string,
  anchor: { before?: string; after?: string; around?: string } = {},
  signal?: AbortSignal,
) {
  return withSnapshot<GlobalMessagePage>(
    api.GET('/api/v1/global-messages/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: id }, query: anchor },
      signal,
    }),
    (page, realtimeSnapshot) => ({
      ...page,
      realtimeSnapshot,
      items: page.items.map((message) => ({ ...message, realtimeSnapshot })),
    }),
  )
}

export function postGlobalMessage(id: string, body: Schemas['GlobalMessageCreate']) {
  return unwrap(
    api.POST('/api/v1/global-messages/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: id } },
      body,
    }),
  )
}

export function scheduleGlobalMessage(id: string, body: Schemas['GlobalScheduledCreate']) {
  return unwrap(
    api.POST('/api/v1/global-messages/conversations/{conversation_id}/scheduled-messages', {
      params: { path: { conversation_id: id } },
      body,
    }),
  )
}

export async function resolveGlobalDestination(id: string) {
  let thread = await fetchGlobalThread(id)
  if (thread.needs_destination) {
    thread = await openGlobalDirect(
      thread.target.workspace_id,
      thread.participants.map((person) => person.user_id),
    )
  }
  if (!thread.writable) throw new ApiError(409, { code: 'conversation.read_only' })
  return thread.target.id
}

export type PrepareAttachments = (destination: string) => Promise<{
  attachments: Attachment[]
  previews: Record<string, string>
}>

export async function withGlobalAttachments<T>(
  id: string,
  prepare: PrepareAttachments,
  deliver: (destination: string, attachmentIds: string[]) => Promise<T>,
) {
  async function attempt() {
    const destination = await resolveGlobalDestination(id)
    const { attachments, previews } = await prepare(destination)
    const result = await deliver(
      destination,
      attachments.map((item) => item.id),
    )
    return { result, previews }
  }
  try {
    return await attempt()
  } catch (error) {
    if (!isApiError(error, 409) || error.code !== 'conversation.write_target_changed') throw error
    return await attempt()
  }
}

export function useMarkAllGlobalRead() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.PUT('/api/v1/global-messages/read')),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: globalKeys.lists })
      void client.invalidateQueries({ queryKey: globalKeys.threads })
    },
  })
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
