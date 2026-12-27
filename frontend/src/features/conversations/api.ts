import {
  queryOptions,
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import type { QueryClient, QueryFunctionContext } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { RealtimeFrame } from '@/api/realtime'
import { followsQuerySnapshot, recordSnapshot, withSnapshot } from '@/api/realtimeSnapshot'
import { postForm } from '@/api/upload'
import { useMembers as useWorkspaceMembers } from '@/features/people/api'
import { globalKeys, openGlobalDirect } from './global/api'

export type Conversation = Schemas['ConversationOut']
export type Membership = Schemas['MembershipOut']
export type Message = Omit<Schemas['MessageOut'], 'forwarded' | 'row_ids' | 'attachments'> & {
  attachments: Attachment[]
  /** Missing on a message still being sent. */
  forwarded?: Schemas['ForwardedOut'] | null
  row_ids?: string[]
  realtimeSnapshot?: string
}
export type MessagePage = Omit<Schemas['MessagePage'], 'items'> & { items: Message[] }
export type Thread = Omit<Schemas['ThreadOut'], 'root' | 'replies'> & {
  root: Message
  replies: Message[]
}
export type Attachment = Omit<Schemas['MessageAttachmentOut'], 'transcript' | 'transcript_state'> &
  Partial<Pick<Schemas['MessageAttachmentOut'], 'transcript' | 'transcript_state'>>
export type Reaction = Schemas['ReactionOut']
export type Member = Schemas['ConversationMemberOut']
export type Revision = Schemas['RevisionOut']
export type SavedMessage = Omit<Schemas['SavedMessageOut'], 'message'> & { message: Message }
export type PresenceEntry = Schemas['PresenceOut']
export type UserStatus = Schemas['StatusOut']
export type NotifyLevel = Schemas['NotifyLevel']
export type AudiencePreview = Schemas['ConversationAudiencePreview']
export type ConversationUpdate = Schemas['ConversationUpdate']
export type WorkspaceMember = Schemas['MemberOut']
export type Notification = Schemas['NotificationOut']

export function setMessageReminder(messageId: string, at: Date) {
  return unwrap(
    api.PUT('/api/v1/messages/{message_id}/reminder', {
      params: { path: { message_id: messageId } },
      body: { due_at: at.toISOString() },
    }),
  )
}

/** Query keys of conversations. Realtime events keep most of them fresh (see events.ts). */
export const conversationKeys = {
  all: ['messaging'] as const,
  list: (workspaceId: string) => ['messaging', 'list', workspaceId] as const,
  one: (conversationId: string) => ['messaging', 'conversation', conversationId] as const,
  browse: (workspaceId: string) => ['messaging', 'browse', workspaceId] as const,
  members: (conversationId: string) => ['messaging', 'members', conversationId] as const,
  timeline: (conversationId: string) => ['messaging', 'timeline', conversationId] as const,
  thread: (rootId: string) => ['messaging', 'thread', rootId] as const,
  pins: (conversationId: string) => ['messaging', 'pins', conversationId] as const,
  files: (conversationId: string) => ['messaging', 'files', conversationId] as const,
  saved: (workspaceId: string) => ['messaging', 'saved', workspaceId] as const,
  revisions: (messageId: string) => ['messaging', 'revisions', messageId] as const,
  presence: (workspaceId: string) => ['messaging', 'presence', workspaceId] as const,
  search: (workspaceId: string, q: string, conversationId: string | null) =>
    ['messaging', 'search', workspaceId, q, conversationId] as const,
  notifications: (workspaceId: string) => ['messaging', 'notifications', workspaceId] as const,
  message: (messageId: string) => ['messaging', 'message', messageId] as const,
}

// --- Conversations ----------------------------------------------------------

export function fetchConversations(
  workspaceId: string,
  includeArchived = false,
  signal?: AbortSignal,
  onResponse?: (response: Response) => void,
) {
  return unwrap(
    api.GET('/api/v1/workspaces/{workspace_id}/conversations', {
      params: {
        path: { workspace_id: workspaceId },
        query: { include_archived: includeArchived },
      },
      signal,
    }),
    onResponse,
  )
}

function conversationListOptions(workspaceId: string | undefined) {
  return queryOptions({
    queryKey: conversationKeys.list(workspaceId ?? ''),
    queryFn: (context) =>
      fetchConversations(
        workspaceId!,
        true,
        context.signal,
        recordSnapshot(context, context.signal),
      ),
    enabled: Boolean(workspaceId),
    // Events keep the list fresh; a reload after a gap comes from RESYNC.
    staleTime: 5 * 60_000,
  })
}

/** The channels the person joined and their direct conversations, with what is unread. */
export function useConversations(workspaceId: string | undefined) {
  return useQuery(conversationListOptions(workspaceId))
}

export function useAccountConversations(workspaceIds: string[]) {
  return useQueries({
    queries: workspaceIds.map(conversationListOptions),
    combine: (lists) => {
      const byId = new Map<string, Conversation>()
      const participants = new Map<string, Conversation['participants']>()
      lists.forEach(({ data }, index) => {
        for (const conversation of data ?? []) {
          if (conversation.workspace_id === workspaceIds[index])
            byId.set(conversation.id, conversation)
          if (conversation.participants?.length)
            participants.set(conversation.id, conversation.participants)
        }
      })
      return {
        data: [...byId.values()].map((conversation) => ({
          ...conversation,
          participants: participants.get(conversation.id) ?? conversation.participants,
        })),
        isPending: lists.some((query) => query.isPending),
        isError: lists.some((query) => query.isError),
        error: lists.find((query) => query.isError)?.error,
        refetch: () =>
          Promise.all(lists.filter((query) => query.isError).map((query) => query.refetch())),
      }
    },
  })
}

export function fetchConversation(conversationId: string, context?: QueryFunctionContext) {
  return unwrap(
    api.GET('/api/v1/conversations/{conversation_id}', {
      params: { path: { conversation_id: conversationId } },
    }),
    context && recordSnapshot(context),
  )
}

export function conversationQueryOptions(conversationId: string) {
  return {
    queryKey: conversationKeys.one(conversationId),
    queryFn: (context: QueryFunctionContext) => fetchConversation(conversationId, context),
    staleTime: 60_000,
  }
}

export function useConversation(conversationId: string | undefined) {
  const queryClient = useQueryClient()
  return useQuery({
    ...conversationQueryOptions(conversationId ?? ''),
    enabled: Boolean(conversationId),
    // A conversation listed in the sidebar opens at once.
    placeholderData: () => findListed(queryClient, conversationId),
  })
}

/** The conversation as the sidebar list has it, if any list holds it. */
export function findListed(
  queryClient: QueryClient,
  conversationId: string | undefined,
): Conversation | undefined {
  if (!conversationId) return undefined
  for (const [, list] of queryClient.getQueriesData<Conversation[]>({
    queryKey: ['messaging', 'list'],
  })) {
    const found = list?.find((item) => item.id === conversationId)
    if (found) return found
  }
  return undefined
}

export function useBrowseChannels(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: conversationKeys.browse(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/channels', {
          params: { path: { workspace_id: workspaceId }, query: { limit: 200 } },
        }),
      ),
    enabled,
    staleTime: 30_000,
  })
}

export function useMembers(conversationId: string | undefined) {
  return useQuery({
    queryKey: conversationKeys.members(conversationId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/conversations/{conversation_id}/members', {
          params: { path: { conversation_id: conversationId! } },
        }),
      ),
    enabled: Boolean(conversationId),
    staleTime: 60_000,
  })
}

/** The people of the workspace, for names, mentions and new conversations. */
export function usePeople(workspaceId: string | undefined) {
  return useWorkspaceMembers(workspaceId ?? '', Boolean(workspaceId))
}

/** Of the accounts that are deleted, the ones that still sign something here. */
export function useDeletedPeople(workspaceId: string) {
  return useQuery({
    queryKey: ['deleted-people', workspaceId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/deleted-people', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    staleTime: 5 * 60_000,
  })
}

/** Replaces one conversation wherever it is cached. */
export function storeConversation(queryClient: QueryClient, conversation: Conversation) {
  queryClient.setQueryData<Conversation>(conversationKeys.one(conversation.id), (current) =>
    mergeConversation(current, conversation),
  )
  const home = conversationKeys.list(conversation.workspace_id)
  queryClient.setQueryData<Conversation[]>(home, (list) => {
    if (!list) return list
    const index = list.findIndex((item) => item.id === conversation.id)
    if (index === -1) return conversation.membership ? [...list, conversation] : list
    const next = [...list]
    next[index] = mergeConversation(list[index], conversation)
    return next
  })
  // The lists of other workspaces that show it (a direct conversation, a channel shown in
  // all workspaces) are told by the server what they list: refreshed, not guessed.
  for (const [key, list] of queryClient.getQueriesData<Conversation[]>({
    queryKey: ['messaging', 'list'],
  })) {
    if (key[2] === conversation.workspace_id) continue
    const listed = list?.some((item) => item.id === conversation.id)
    if (listed || shownEverywhere(conversation)) {
      void queryClient.invalidateQueries({ queryKey: key, exact: true })
    }
  }
}

/** Whether its members find it in the lists of their other workspaces too. */
export function shownEverywhere(conversation: Conversation): boolean {
  return conversation.kind !== 'channel' || conversation.show_in_all_workspaces === true
}

/** Events carry no membership: keep the one already known. */
export function mergeConversation(
  current: Conversation | undefined,
  next: Conversation,
): Conversation {
  if (!current) return next
  return {
    ...next,
    membership: next.membership ?? current.membership,
    can_manage: next.can_manage ?? current.can_manage,
  }
}

export function patchConversation(
  queryClient: QueryClient,
  workspaceId: string | null,
  conversationId: string,
  patch: (conversation: Conversation) => Conversation,
  frame?: RealtimeFrame,
) {
  const one = conversationKeys.one(conversationId)
  if (followsQuerySnapshot(queryClient, one, frame))
    queryClient.setQueryData<Conversation>(one, (current) => (current ? patch(current) : current))
  const lists = workspaceId
    ? [[conversationKeys.list(workspaceId)] as const]
    : queryClient
        .getQueriesData<Conversation[]>({ queryKey: ['messaging', 'list'] })
        .map(([key]) => [key] as const)
  for (const [key] of lists) {
    if (!followsQuerySnapshot(queryClient, key, frame)) continue
    queryClient.setQueryData<Conversation[]>(key, (list) =>
      list?.map((item) => (item.id === conversationId ? patch(item) : item)),
    )
  }
}

export function removeConversation(
  queryClient: QueryClient,
  conversationId: string,
  frame?: RealtimeFrame,
) {
  for (const [key, list] of queryClient.getQueriesData<Conversation[]>({
    queryKey: ['messaging', 'list'],
  })) {
    if (
      list?.some((item) => item.id === conversationId) &&
      followsQuerySnapshot(queryClient, key, frame)
    )
      queryClient.setQueryData(
        key,
        list.filter((item) => item.id !== conversationId),
      )
  }
}

export function useCreateChannel(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ projectId, ...body }: Schemas['ChannelCreate'] & { projectId: string }) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/channels', {
          params: { path: { project_id: projectId } },
          body,
        }),
      ),
    onSuccess: (conversation) => {
      storeConversation(queryClient, conversation)
      void queryClient.invalidateQueries({ queryKey: conversationKeys.browse(workspaceId) })
    },
  })
}

export function useOpenDirect(workspaceId: string, requireCurrentWorkspace = false) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (userIds: string[]) => {
      const thread = await openGlobalDirect(workspaceId, userIds, requireCurrentWorkspace)
      queryClient.setQueryData(globalKeys.thread(thread.id), thread)
      void queryClient.invalidateQueries({ queryKey: globalKeys.lists })
      return thread.target
    },
    onSuccess: (conversation) => storeConversation(queryClient, conversation),
  })
}

export function useUpdateConversation(conversationId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ConversationUpdate) =>
      unwrap(
        api.PATCH('/api/v1/conversations/{conversation_id}', {
          params: { path: { conversation_id: conversationId } },
          body,
        }),
      ),
    onSuccess: (conversation) => storeConversation(queryClient, conversation),
  })
}

export function useAudiencePreview(
  conversationId: string,
  change: { level_rank?: number; is_private?: boolean } | null,
) {
  return useQuery({
    queryKey: ['messaging', 'audience', conversationId, change],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/conversations/{conversation_id}/audience-preview', {
          params: { path: { conversation_id: conversationId }, query: change ?? {} },
        }),
      ),
    enabled: change !== null,
  })
}

type ConversationAction = 'join' | 'archive' | 'unarchive'

export function useConversationAction(conversationId: string, action: ConversationAction) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => {
      const options = { params: { path: { conversation_id: conversationId } } }
      if (action === 'join') {
        return unwrap(api.POST('/api/v1/conversations/{conversation_id}/join', options))
      }
      if (action === 'archive') {
        return unwrap(api.POST('/api/v1/conversations/{conversation_id}/archive', options))
      }
      return unwrap(api.POST('/api/v1/conversations/{conversation_id}/unarchive', options))
    },
    onSuccess: (conversation) => {
      storeConversation(queryClient, conversation)
      void queryClient.invalidateQueries({ queryKey: conversationKeys.members(conversationId) })
    },
  })
}

export function useLeaveConversation(conversation: Conversation) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/conversations/{conversation_id}/leave', {
          params: { path: { conversation_id: conversation.id } },
        }),
      ),
    onSuccess: () => {
      removeConversation(queryClient, conversation.id)
      void queryClient.invalidateQueries({ queryKey: conversationKeys.one(conversation.id) })
      void queryClient.invalidateQueries({
        queryKey: conversationKeys.browse(conversation.workspace_id),
      })
    },
  })
}

export function useSetMember(conversationId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ userId, isManager }: { userId: string; isManager: boolean }) =>
      unwrap(
        api.PUT('/api/v1/conversations/{conversation_id}/members/{user_id}', {
          params: { path: { conversation_id: conversationId, user_id: userId } },
          body: { is_manager: isManager },
        }),
      ),
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: conversationKeys.members(conversationId) }),
  })
}

export function useRemoveMember(conversationId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (userId: string) =>
      unwrap(
        api.DELETE('/api/v1/conversations/{conversation_id}/members/{user_id}', {
          params: { path: { conversation_id: conversationId, user_id: userId } },
        }),
      ),
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: conversationKeys.members(conversationId) }),
  })
}

export function useSetPreferences(conversationId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['PreferencesUpdate']) =>
      unwrap(
        api.PATCH('/api/v1/conversations/{conversation_id}/preferences', {
          params: { path: { conversation_id: conversationId } },
          body,
          keepalive: true,
        }),
      ),
    onSuccess: (conversation) => storeConversation(queryClient, conversation),
  })
}

// --- Messages ---------------------------------------------------------------

export const PAGE_SIZE = 50

export function fetchMessages(
  conversationId: string,
  anchor: { before?: string; after?: string; around?: string } = {},
  limit = PAGE_SIZE,
  signal?: AbortSignal,
): Promise<MessagePage> {
  return withSnapshot<MessagePage>(
    api.GET('/api/v1/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: conversationId }, query: { ...anchor, limit } },
      signal,
    }),
    (page, realtimeSnapshot) => ({
      ...page,
      items: page.items.map((message) => ({ ...message, realtimeSnapshot })),
    }),
  )
}

export function fetchThread(
  rootId: string,
  anchor: { before?: string; after?: string; around?: string } = {},
  signal?: AbortSignal,
): Promise<Thread> {
  return withSnapshot<Thread>(
    api.GET('/api/v1/messages/{message_id}/thread', {
      params: { path: { message_id: rootId }, query: { ...anchor, limit: PAGE_SIZE } },
      signal,
    }),
    (thread, realtimeSnapshot) => ({
      ...thread,
      root: { ...thread.root, realtimeSnapshot },
      replies: thread.replies.map((message) => ({ ...message, realtimeSnapshot })),
    }),
  )
}

export function postMessage(conversationId: string, body: Schemas['MessageCreate']) {
  return unwrap(
    api.POST('/api/v1/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: conversationId } },
      body,
    }),
  )
}

export function editMessage(messageId: string, body: string) {
  return unwrap(
    api.PATCH('/api/v1/messages/{message_id}', {
      params: { path: { message_id: messageId } },
      body: { body },
    }),
  )
}

export function deleteMessage(messageId: string) {
  return unwrap(
    api.DELETE('/api/v1/messages/{message_id}', { params: { path: { message_id: messageId } } }),
  )
}

export function setReaction(messageId: string, emoji: string, present: boolean) {
  const options = { params: { path: { message_id: messageId, emoji } } }
  return unwrap(
    present
      ? api.PUT('/api/v1/messages/{message_id}/reactions/{emoji}', options)
      : api.DELETE('/api/v1/messages/{message_id}/reactions/{emoji}', options),
  )
}

export function postPoll(conversationId: string, body: Schemas['PollCreate']) {
  return unwrap(
    api.POST('/api/v1/conversations/{conversation_id}/polls', {
      params: { path: { conversation_id: conversationId } },
      body,
    }),
  )
}

/** Replaces what the person chose in a poll; no option takes the vote back. */
export function voteInPoll(messageId: string, options: number[]) {
  return unwrap(
    api.PUT('/api/v1/messages/{message_id}/vote', {
      params: { path: { message_id: messageId } },
      body: { options },
    }),
  )
}

export function closePoll(messageId: string) {
  return unwrap(
    api.POST('/api/v1/messages/{message_id}/close-poll', {
      params: { path: { message_id: messageId } },
    }),
  )
}

/** Answers a bot's message with one of its buttons. */
export function pressButton(messageId: string, buttonId: string) {
  return unwrap(
    api.POST('/api/v1/messages/{message_id}/button', {
      params: { path: { message_id: messageId } },
      body: { button_id: buttonId },
    }),
  )
}

/** Removes the preview of one link of a message (its author). */
export function removeLinkPreview(messageId: string, url: string) {
  return unwrap(
    api.DELETE('/api/v1/messages/{message_id}/previews', {
      params: { path: { message_id: messageId }, query: { url } },
    }),
  )
}

export function setPinned(messageId: string, pinned: boolean) {
  const options = { params: { path: { message_id: messageId } } }
  return unwrap(
    pinned
      ? api.PUT('/api/v1/messages/{message_id}/pin', options)
      : api.DELETE('/api/v1/messages/{message_id}/pin', options),
  )
}

export function setSaved(messageId: string, saved: boolean) {
  const options = { params: { path: { message_id: messageId } } }
  return unwrap(
    saved
      ? api.PUT('/api/v1/messages/{message_id}/saved', options)
      : api.DELETE('/api/v1/messages/{message_id}/saved', options),
  )
}

export function setFollowing(rootId: string, following: boolean) {
  const options = { params: { path: { message_id: rootId } } }
  return unwrap(
    following
      ? api.PUT('/api/v1/messages/{message_id}/follow', options)
      : api.DELETE('/api/v1/messages/{message_id}/follow', options),
  )
}

export function markRead(conversationId: string, messageId?: string) {
  return unwrap(
    api.POST('/api/v1/conversations/{conversation_id}/read', {
      params: { path: { conversation_id: conversationId } },
      body: { message_id: messageId ?? null },
    }),
  )
}

export function markUnread(conversationId: string, messageId: string) {
  return unwrap(
    api.POST('/api/v1/conversations/{conversation_id}/unread', {
      params: { path: { conversation_id: conversationId } },
      body: { message_id: messageId },
    }),
  )
}

export function uploadAttachment(
  conversationId: string,
  file: File,
  options: { onProgress?: (fraction: number) => void; signal?: AbortSignal },
) {
  const form = new FormData()
  form.append('file', file)
  return postForm<Attachment>(
    `/api/v1/conversations/${encodeURIComponent(conversationId)}/attachments`,
    form,
    options,
  )
}

export function attachmentUrl(conversationId: string, attachmentId: string) {
  return `/api/v1/conversations/${encodeURIComponent(conversationId)}/attachments/${encodeURIComponent(attachmentId)}/content`
}

export function useMessage(messageId: string | undefined) {
  return useQuery({
    queryKey: conversationKeys.message(messageId ?? ''),
    queryFn: () =>
      withSnapshot<Message>(
        api.GET('/api/v1/messages/{message_id}', {
          params: { path: { message_id: messageId! } },
        }),
        (message, realtimeSnapshot) => ({ ...message, realtimeSnapshot }),
      ),
    enabled: Boolean(messageId),
    staleTime: 60_000,
  })
}

export function useRevisions(messageId: string, enabled: boolean) {
  return useQuery({
    queryKey: conversationKeys.revisions(messageId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/messages/{message_id}/revisions', {
          params: { path: { message_id: messageId } },
        }),
      ),
    enabled,
  })
}

/** Lists of what people wrote leave out the system lines of a history. */
const written = (message: Message) => !message.system

export function usePins(conversationId: string, enabled: boolean) {
  return useQuery({
    queryKey: conversationKeys.pins(conversationId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/conversations/{conversation_id}/pins', {
          params: { path: { conversation_id: conversationId } },
        }),
      ),
    select: (messages: Message[]) => messages.filter(written),
    enabled,
  })
}

const FILES_AT_ONCE = 50

/** The files posted in a conversation, newest first, from every workspace a direct one spans. */
export function useConversationFiles(conversationIds: string[]) {
  return useInfiniteQuery({
    queryKey: conversationKeys.files(conversationIds.join(',')),
    // Where each source goes on; a source read to its end is left out.
    initialPageParam: Object.fromEntries(conversationIds.map((id) => [id, 0])),
    queryFn: async ({ pageParam, signal }) => {
      const pages = await Promise.all(
        Object.entries(pageParam).map(async ([id, offset]) => {
          const page = await unwrap(
            api.GET('/api/v1/conversations/{conversation_id}/files', {
              params: {
                path: { conversation_id: id },
                query: { limit: FILES_AT_ONCE, offset },
              },
              signal,
            }),
          )
          return { id, offset, page }
        }),
      )
      return {
        items: pages.flatMap(({ id, page }) =>
          page.items.map((item) => ({ ...item, conversation_id: id })),
        ),
        next: Object.fromEntries(
          pages
            .filter(({ page }) => page.has_more)
            .map(({ id, offset }) => [id, offset + FILES_AT_ONCE]),
        ),
      }
    },
    getNextPageParam: (last) => (Object.keys(last.next).length ? last.next : undefined),
    refetchOnMount: 'always',
  })
}

export function useSavedMessages(workspaceId: string) {
  return useQuery({
    queryKey: conversationKeys.saved(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/saved-messages', {
          params: { path: { workspace_id: workspaceId }, query: { limit: 200 } },
        }),
      ),
    select: (items: SavedMessage[]) => items.filter((item) => written(item.message)),
    staleTime: 30_000,
  })
}

export function useMessageSearch(
  workspaceId: string,
  q: string,
  conversationId: string | null,
  enabled = true,
) {
  return useQuery({
    queryKey: conversationKeys.search(workspaceId, q, conversationId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/messages/search', {
          params: {
            path: { workspace_id: workspaceId },
            query: { q, conversation_id: conversationId, limit: 50 },
          },
        }),
      ),
    select: (page) => ({ ...page, items: page.items.filter(written) }),
    enabled: enabled && q.trim().length > 0,
    staleTime: 15_000,
  })
}

export function useNotifications(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: conversationKeys.notifications(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/messaging/notifications', {
          params: { query: { workspace_id: workspaceId, limit: 100 } },
        }),
      ),
    enabled,
    staleTime: 15_000,
  })
}

// --- Presence ---------------------------------------------------------------

export function usePresence(workspaceId: string | undefined) {
  return useQuery({
    queryKey: conversationKeys.presence(workspaceId ?? ''),
    queryFn: (context) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/presence', {
          params: { path: { workspace_id: workspaceId! } },
        }),
        recordSnapshot(context),
      ),
    enabled: Boolean(workspaceId),
    // Expired connections, statuses and notification pauses can disappear without an event.
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
    refetchOnWindowFocus: 'always',
  })
}
