import { useEffect, useRef } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useSyncExternalStore } from 'react'
import { RESYNC } from '@/api/realtime'
import { refreshMyStatus, statusKeys } from '@/features/account/status/api'
import type { MyStatus } from '@/features/account/status/api'
import type { Contact } from '@/features/guests/api'
import { useRealtime } from '@/api/RealtimeProvider'
import { globalKeys } from './global/api'
import type { GlobalThread } from './global/api'
import { addLine, settleInvocation } from './commands/ephemeral'
import {
  conversationKeys,
  findListed,
  patchConversation,
  removeConversation,
  shownEverywhere,
} from './api'
import type { Conversation, Message, NotifyLevel, PresenceEntry, UserStatus } from './api'
import {
  inThread,
  inTimeline,
  markDeleted,
  replace,
  upsert,
  withReaction,
  withThread,
} from './timeline'
import type { ThreadState, ThreadSummary, Timeline } from './timeline'

/*
 * Keeps the conversation caches in step with the realtime stream (backend
 * syna.messaging lists the events). Mounted once per workspace, by the
 * conversations section of the sidebar. The list of a workspace also holds the
 * conversations of other workspaces shown everywhere: a change to a conversation is
 * applied to every list that holds it.
 */

// --- What is on screen ------------------------------------------------------

/** Conversations the person is reading right now, scrolled to the newest message. */
const reading = new Set<string>()

export function setReading(conversationId: string, value: boolean) {
  if (value) reading.add(conversationId)
  else reading.delete(conversationId)
}

export function isReading(conversationId: string) {
  return reading.has(conversationId)
}

// --- Typing -----------------------------------------------------------------

// A typing signal is repeated while the person types; it fades after this.
const TYPING_MS = 6_000
const typing = new Map<string, Map<string, number>>()
const typingListeners = new Set<() => void>()
let typingVersion = 0

const typingKey = (conversationId: string, rootId: string | null) =>
  `${conversationId}:${rootId ?? ''}`

function notifyTyping() {
  typingVersion += 1
  for (const listener of typingListeners) listener()
}

function setTyping(key: string, userId: string, on: boolean) {
  const people = typing.get(key) ?? new Map<string, number>()
  if (on) {
    people.set(userId, Date.now() + TYPING_MS)
    setTimeout(() => {
      if ((people.get(userId) ?? 0) <= Date.now()) {
        people.delete(userId)
        notifyTyping()
      }
    }, TYPING_MS + 50)
  } else if (!people.delete(userId)) {
    return
  }
  typing.set(key, people)
  notifyTyping()
}

/** Who is typing in a conversation or one of its threads, except the person. */
export function useTyping(conversationId: string, rootId: string | null, me: string): string[] {
  useSyncExternalStore(
    (listener) => {
      typingListeners.add(listener)
      return () => typingListeners.delete(listener)
    },
    () => typingVersion,
  )
  // Expired signals are removed by their timer.
  const people = typing.get(typingKey(conversationId, rootId))
  return people ? [...people.keys()].filter((id) => id !== me) : []
}

// --- Cache changes ----------------------------------------------------------

export function changeTimelines(
  queryClient: QueryClient,
  conversationId: string,
  change: (timeline: Timeline) => Timeline,
) {
  queryClient.setQueryData<Timeline>(conversationKeys.timeline(conversationId), (current) =>
    current ? change(current) : current,
  )
  queryClient.setQueriesData<Timeline>({ queryKey: globalKeys.timelines }, (current) =>
    current?.sourceIds?.includes(conversationId) ? change(current) : current,
  )
}

function changeThread(
  queryClient: QueryClient,
  rootId: string,
  change: (thread: ThreadState) => ThreadState,
) {
  queryClient.setQueryData<ThreadState>(conversationKeys.thread(rootId), (current) =>
    current ? change(current) : current,
  )
}

/** A message as it now is, wherever it shows. */
export function applyMessage(queryClient: QueryClient, message: Message) {
  if (inTimeline(message)) {
    changeTimelines(queryClient, message.conversation_id, (timeline) => upsert(timeline, message))
  }
  if (message.thread_root_id) {
    changeThread(queryClient, message.thread_root_id, (thread) =>
      inThread(thread, (timeline) => upsert(timeline, message)),
    )
  }
  changeThread(queryClient, message.id, (thread) => ({ ...thread, root: message }))
  queryClient.setQueryData<Message>(conversationKeys.message(message.id), (current) =>
    current ? message : current,
  )
}

export function applyReadState(
  queryClient: QueryClient,
  state: {
    conversation_id: string
    last_read_seq: number
    unread_count: number
    mention_count: number
  },
) {
  patchConversation(queryClient, null, state.conversation_id, (conversation) => ({
    ...conversation,
    membership: conversation.membership
      ? {
          ...conversation.membership,
          last_read_seq: state.last_read_seq,
          unread_count: state.unread_count,
          mention_count: state.mention_count,
        }
      : null,
  }))
  queryClient.setQueriesData<GlobalThread>({ queryKey: globalKeys.threads }, (thread) => {
    if (!thread?.sources.some((source) => source.conversation_id === state.conversation_id))
      return thread
    return {
      ...thread,
      sources: thread.sources.map((source) =>
        source.conversation_id === state.conversation_id
          ? { ...source, last_read_seq: state.last_read_seq, unread_count: state.unread_count }
          : source,
      ),
    }
  })
}

/** A change to one message, in every place it is loaded. */
export function changeMessage(
  queryClient: QueryClient,
  conversationId: string,
  messageId: string,
  rootId: string | null,
  change: (message: Message) => Message,
) {
  changeTimelines(queryClient, conversationId, (timeline) => replace(timeline, messageId, change))
  if (rootId) {
    changeThread(queryClient, rootId, (thread) =>
      inThread(thread, (timeline) => replace(timeline, messageId, change)),
    )
  }
  changeThread(queryClient, messageId, (thread) => ({ ...thread, root: change(thread.root) }))
}

function threadRootOf(queryClient: QueryClient, conversationId: string, messageId: string) {
  const timeline = queryClient.getQueryData<Timeline>(conversationKeys.timeline(conversationId))
  const found = timeline?.items.find((item) => item.id === messageId)
  if (found) return found.thread_root_id
  for (const [, merged] of queryClient.getQueriesData<Timeline>({
    queryKey: globalKeys.timelines,
  })) {
    const message = merged?.items.find((item) => item.id === messageId)
    if (message) return message.thread_root_id
  }
  for (const [, thread] of queryClient.getQueriesData<ThreadState>({
    queryKey: ['messaging', 'thread'],
  })) {
    const reply = thread?.items.find((item) => item.id === messageId)
    if (reply) return reply.thread_root_id
  }
  return null
}

function patchPresence(
  queryClient: QueryClient,
  userId: string,
  change: (entry: PresenceEntry | undefined) => PresenceEntry | undefined,
) {
  for (const [key, list] of queryClient.getQueriesData<PresenceEntry[]>({
    queryKey: ['messaging', 'presence'],
  })) {
    if (!list) continue
    const current = list.find((entry) => entry.user_id === userId)
    const next = change(current)
    const others = list.filter((entry) => entry.user_id !== userId)
    queryClient.setQueryData(key, next ? [...others, next] : others)
  }
}

/** A guest's people are their contacts: the same changes reach them there. */
function patchContact(queryClient: QueryClient, userId: string, change: Partial<Contact>) {
  for (const [key, list] of queryClient.getQueriesData<Contact[]>({
    queryKey: ['guests', 'contacts'],
  })) {
    if (!list?.some((contact) => contact.user_id === userId)) continue
    queryClient.setQueryData(
      key,
      list.map((contact) => (contact.user_id === userId ? { ...contact, ...change } : contact)),
    )
  }
}

interface Ids {
  conversation_id: string
  message_id: string
}

/** Subscribes the caches of conversations to the realtime stream. */
export function useMessagingEvents(workspaceId: string, me: string) {
  const queryClient = useQueryClient()
  const listKey = conversationKeys.list(workspaceId)
  const known = (conversationId: string) =>
    queryClient
      .getQueryData<Conversation[]>(listKey)
      ?.some((conversation) => conversation.id === conversationId)

  const listRefresh = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => () => clearTimeout(listRefresh.current), [])
  const refreshGlobalList = () => {
    if (listRefresh.current) return
    listRefresh.current = setTimeout(() => {
      listRefresh.current = undefined
      void queryClient.invalidateQueries({ queryKey: globalKeys.lists })
    }, 120)
  }
  const refreshGlobalThread = (id: string) => {
    for (const [key, data] of queryClient.getQueriesData<GlobalThread>({
      queryKey: globalKeys.threads,
    })) {
      if (data?.sources.some((source) => source.conversation_id === id))
        void queryClient.invalidateQueries({ queryKey: key })
    }
  }
  useRealtime('read.updated', refreshGlobalList)
  useRealtime('conversation.created', () => {
    refreshGlobalList()
    void queryClient.invalidateQueries({ queryKey: globalKeys.threads })
  })
  useRealtime('conversation.updated', () => {
    refreshGlobalList()
    void queryClient.invalidateQueries({ queryKey: globalKeys.threads })
    void queryClient.invalidateQueries({ queryKey: globalKeys.timelines })
  })
  useRealtime<{ conversation_id: string }>('preferences.updated', (data) =>
    refreshGlobalThread(data.conversation_id),
  )
  useRealtime('access.changed', () => void queryClient.resetQueries({ queryKey: globalKeys.all }))
  useRealtime('membership.added', () => void queryClient.resetQueries({ queryKey: globalKeys.all }))
  useRealtime(
    'membership.removed',
    () => void queryClient.resetQueries({ queryKey: globalKeys.all }),
  )
  useRealtime<{ resumed: boolean }>('hello', ({ resumed }) => {
    if (resumed) void queryClient.resetQueries({ queryKey: globalKeys.all })
  })
  useRealtime(RESYNC, () => void queryClient.resetQueries({ queryKey: globalKeys.all }))

  useRealtime<{ message: Message }>('message.created', ({ message }) => {
    applyMessage(queryClient, message)
    refreshGlobalList()
    for (const [key, data] of queryClient.getQueriesData<GlobalThread>({
      queryKey: globalKeys.threads,
    })) {
      const source = data?.sources.find(
        (source) => source.conversation_id === message.conversation_id,
      )
      if (!source || !data) continue
      if (message.author_kind === 'person' && data.target.id !== message.conversation_id) {
        void queryClient.invalidateQueries({ queryKey: key })
      } else if (message.seq > source.last_seq && !queryClient.getQueryState(key)?.isInvalidated) {
        queryClient.setQueryData<GlobalThread>(key, {
          ...data,
          sources: data.sources.map((item) =>
            item === source ? { ...item, last_seq: message.seq } : item,
          ),
        })
      }
    }
    setTyping(typingKey(message.conversation_id, message.thread_root_id), message.author_id!, false)
    if (!findListed(queryClient, message.conversation_id)) {
      // A direct conversation someone just started with the person.
      void queryClient.invalidateQueries({ queryKey: ['messaging', 'list'] })
      return
    }
    const mine = message.author_id === me
    // A system line never counts as unread.
    const counts =
      inTimeline(message) && !mine && !message.system && !isReading(message.conversation_id)
    patchConversation(queryClient, null, message.conversation_id, (conversation) => ({
      ...conversation,
      last_seq: Math.max(conversation.last_seq, message.seq),
      last_message_at: message.created_at,
      membership:
        conversation.membership && counts
          ? {
              ...conversation.membership,
              unread_count: conversation.membership.unread_count + 1,
            }
          : conversation.membership,
    }))
  })

  useRealtime<{
    conversation_id: string
    thread_root_id: string | null
    invocation_id: string
    command: string
    bot: { name: string }
    body: string
  }>('message.ephemeral', (data) => {
    // A bot's answer to a command, for this person alone: never stored.
    settleInvocation(data.invocation_id)
    addLine({
      conversationId: data.conversation_id,
      threadRootId: data.thread_root_id,
      from: data.bot.name,
      body: data.body,
    })
  })

  useRealtime<{ message: Message }>('message.updated', ({ message }) => {
    applyMessage(queryClient, message)
    void queryClient.invalidateQueries({ queryKey: ['global-messages', 'pins'] })
    void queryClient.invalidateQueries({ queryKey: conversationKeys.pins(message.conversation_id) })
  })

  useRealtime<{
    conversation_id: string
    message_id: string
    thread_root_id: string | null
  }>('message.deleted', (data, frame) => {
    refreshGlobalList()
    refreshGlobalThread(data.conversation_id)
    void queryClient.invalidateQueries({ queryKey: ['global-messages', 'pins'] })
    const at = frame.at ?? new Date().toISOString()
    changeTimelines(queryClient, data.conversation_id, (timeline) =>
      markDeleted(timeline, data.message_id, at),
    )
    if (data.thread_root_id) {
      changeThread(queryClient, data.thread_root_id, (thread) =>
        inThread(thread, (timeline) => markDeleted(timeline, data.message_id, at)),
      )
    }
    changeThread(queryClient, data.message_id, (thread) => ({
      ...thread,
      root: { ...thread.root, body: null, attachments: [], reactions: [], deleted_at: at },
    }))
    void queryClient.invalidateQueries({ queryKey: conversationKeys.pins(data.conversation_id) })
  })

  useRealtime<ThreadSummary & { conversation_id: string }>('thread.updated', (summary) => {
    const rootId = threadRootOf(queryClient, summary.conversation_id, summary.root_id)
    changeMessage(queryClient, summary.conversation_id, summary.root_id, rootId, (message) =>
      withThread(message, summary),
    )
  })

  const reaction = (added: boolean) => (data: Ids & { emoji: string; user_id: string }) => {
    const rootId = threadRootOf(queryClient, data.conversation_id, data.message_id)
    changeMessage(queryClient, data.conversation_id, data.message_id, rootId, (message) =>
      withReaction(message, data.emoji, data.user_id, added),
    )
  }
  useRealtime('reaction.added', reaction(true))
  useRealtime('reaction.removed', reaction(false))

  useRealtime<{ conversation_id: string; user_id: string; thread_root_id: string | null }>(
    'typing',
    (data) => setTyping(typingKey(data.conversation_id, data.thread_root_id), data.user_id, true),
  )

  useRealtime<{
    conversation_id: string
    last_read_seq: number
    unread_count: number
    mention_count: number
  }>('read.updated', (state) => {
    applyReadState(queryClient, state)
    void queryClient.invalidateQueries({ queryKey: conversationKeys.notifications(workspaceId) })
  })

  useRealtime<{ conversation_id: string; notify: NotifyLevel; muted: boolean }>(
    'preferences.updated',
    (data) => {
      patchConversation(queryClient, null, data.conversation_id, (conversation) => ({
        ...conversation,
        membership: conversation.membership
          ? { ...conversation.membership, notify: data.notify, muted: data.muted }
          : null,
      }))
    },
  )

  useRealtime<{ kind: string; conversation_id: string }>('notification.created', (data) => {
    if (data.kind === 'mention' && !isReading(data.conversation_id)) {
      patchConversation(queryClient, null, data.conversation_id, (conversation) => ({
        ...conversation,
        membership: conversation.membership
          ? {
              ...conversation.membership,
              mention_count: conversation.membership.mention_count + 1,
            }
          : null,
      }))
    }
    void queryClient.invalidateQueries({ queryKey: conversationKeys.notifications(workspaceId) })
  })
  useRealtime('notification.read', () => {
    void queryClient.invalidateQueries({ queryKey: conversationKeys.notifications(workspaceId) })
  })

  useRealtime<{ conversation: Conversation }>('conversation.created', ({ conversation }) => {
    const here = conversation.workspace_id === workspaceId
    if (!here)
      void queryClient.invalidateQueries({
        queryKey: conversationKeys.list(conversation.workspace_id),
      })
    if (!here && !shownEverywhere(conversation)) return
    void queryClient.invalidateQueries({ queryKey: listKey })
    if (here) void queryClient.invalidateQueries({ queryKey: conversationKeys.browse(workspaceId) })
  })

  useRealtime<{ conversation: Conversation }>('conversation.updated', ({ conversation }) => {
    patchConversation(queryClient, null, conversation.id, (current) => ({
      ...conversation,
      membership: current.membership,
      can_manage: current.can_manage,
    }))
    // Shown in all workspaces, or no longer: the list of this one changes.
    const elsewhere = conversation.workspace_id !== workspaceId
    if (elsewhere && Boolean(known(conversation.id)) !== shownEverywhere(conversation)) {
      void queryClient.invalidateQueries({ queryKey: listKey })
    }
    void queryClient.invalidateQueries({ queryKey: conversationKeys.browse(workspaceId) })
  })

  useRealtime<{ conversation_id: string; user_id: string }>('membership.added', (data) => {
    if (data.user_id === me) void queryClient.invalidateQueries({ queryKey: ['messaging', 'list'] })
    void queryClient.invalidateQueries({ queryKey: conversationKeys.members(data.conversation_id) })
  })
  useRealtime<{ conversation_id: string; user_id: string }>('membership.updated', (data) => {
    if (data.user_id === me) {
      void queryClient.invalidateQueries({ queryKey: conversationKeys.one(data.conversation_id) })
      void queryClient.invalidateQueries({ queryKey: listKey })
    }
    void queryClient.invalidateQueries({ queryKey: conversationKeys.members(data.conversation_id) })
  })
  useRealtime<{ conversation_id: string; user_id: string }>('membership.removed', (data) => {
    if (data.user_id === me) {
      removeConversation(queryClient, data.conversation_id)
      void queryClient.invalidateQueries({ queryKey: conversationKeys.one(data.conversation_id) })
    }
    void queryClient.invalidateQueries({ queryKey: conversationKeys.members(data.conversation_id) })
  })

  useRealtime<{ workspace_id: string }>('access.changed', (data) => {
    // Conversations of other workspaces listed here follow the access of their own.
    void queryClient.invalidateQueries({ queryKey: listKey })
    if (data.workspace_id !== workspaceId) return
    // The changed access can affect open documents, lists, search results and notifications.
    void queryClient.invalidateQueries()
  })

  useRealtime<{ user_id: string; presence: PresenceEntry['presence'] }>(
    'presence.changed',
    (data, event) => {
      patchPresence(queryClient, data.user_id, (entry) =>
        data.presence === 'offline' && !entry?.status && !entry?.notifications_paused_until
          ? undefined
          : {
              user_id: data.user_id,
              presence: data.presence,
              status: entry?.status ?? null,
              notifications_paused_until: entry?.notifications_paused_until ?? null,
            },
      )
      patchContact(queryClient, data.user_id, { presence: data.presence })
      // Set as away or active from another tab.
      if (data.user_id !== me || event.workspace_id !== workspaceId) return
      // Online implies the manual away flag is clear. Away can also mean an idle tab.
      if (data.presence === 'online')
        queryClient.setQueryData<MyStatus>(statusKeys.mine, (status) =>
          status?.away ? { ...status, away: false } : status,
        )
      else if (data.presence === 'away') refreshMyStatus(queryClient)
    },
  )

  useRealtime<{
    user_id: string
    status: UserStatus | null
    notifications_paused_until: string | null
  }>('status.changed', (data) => {
    patchPresence(queryClient, data.user_id, (entry) =>
      entry || data.status || data.notifications_paused_until
        ? {
            user_id: data.user_id,
            presence: entry?.presence ?? 'offline',
            status: data.status,
            notifications_paused_until: data.notifications_paused_until,
          }
        : undefined,
    )
    patchContact(queryClient, data.user_id, {
      status: data.status,
      notifications_paused_until: data.notifications_paused_until,
    })
    if (data.user_id === me) refreshMyStatus(queryClient)
  })

  useRealtime(RESYNC, () => {
    // The stream could not say what was missed: load again what is on screen.
    void queryClient.invalidateQueries({ queryKey: conversationKeys.all })
  })
}
