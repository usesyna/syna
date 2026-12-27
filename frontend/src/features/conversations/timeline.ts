import type { Message, MessagePage, Thread } from './api'

/*
 * The messages loaded of one conversation (or one thread), kept in the query
 * cache and changed in place by what the person does and by realtime events.
 * Pure functions: they return a new value and never mutate their input.
 */

/** A message being sent from this browser, before the server has it. */
export interface Outgoing {
  /** The local id that stands in for the message until the server answers. */
  clientId: string
  /** Sent with it every time, so that a retry never posts it twice. */
  attemptId: string
  state: 'sending' | 'failed'
  error?: unknown
  /** Files of the message, sent again with it on a retry. */
  attachmentIds: string[]
  broadcast: boolean
}

export type TimelineMessage = Message & {
  outgoing?: Outgoing
  /** The id of its stand-in, for a message sent from here: its row keeps its place. */
  localKey?: string
}

export interface Timeline {
  /** Oldest first. Messages being sent come last. */
  items: TimelineMessage[]
  hasOlder: boolean
  /** True when the newest messages are not loaded, after jumping back to an old one. */
  hasNewer: boolean
  sourceIds?: readonly string[]
  positions?: Record<string, number>
  realtimeSnapshot?: string
}

export interface ThreadSummary {
  root_id: string
  reply_count: number
  reply_user_ids: string[]
  last_reply_at: string | null
}

const isOutgoing = (message: TimelineMessage) => message.outgoing !== undefined

/** Whether a message shows in the main timeline (not a reply kept in its thread). */
export function inTimeline(message: Pick<Message, 'thread_root_id' | 'broadcast'>): boolean {
  return message.thread_root_id === null || message.broadcast
}

type HistoryPage = MessagePage & { positions?: Record<string, number>; realtimeSnapshot?: string }

export function fromPage(page: HistoryPage): Timeline {
  return {
    items: page.items,
    hasOlder: page.has_older,
    hasNewer: page.has_newer,
    positions: page.positions,
    realtimeSnapshot: page.realtimeSnapshot,
  }
}

function compare(timeline: Timeline, a: Message, b: Message): number {
  if (!timeline.sourceIds || timeline.sourceIds.length < 2) return a.seq - b.seq
  const timestamp = (stamp: string) =>
    stamp.replace(
      /(?:\.(\d+))?Z$/,
      (_, fraction: string | undefined) => `.${(fraction ?? '').padEnd(6, '0')}Z`,
    )
  const first = timestamp(a.created_at)
  const second = timestamp(b.created_at)
  return first < second ? -1 : first > second ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0
}

function inOrder(timeline: Timeline, items: TimelineMessage[]): TimelineMessage[] {
  const known = items.filter((item) => !isOutgoing(item)).sort((a, b) => compare(timeline, a, b))
  return [...known, ...items.filter(isOutgoing)]
}

function unique(items: TimelineMessage[]): TimelineMessage[] {
  const seen = new Map<string, TimelineMessage>()
  for (const item of items) seen.set(item.id, item)
  return [...seen.values()]
}

export function prependOlder(timeline: Timeline, page: HistoryPage): Timeline {
  return {
    ...timeline,
    items: inOrder(timeline, unique([...page.items, ...timeline.items])),
    hasOlder: page.has_older,
  }
}

export function appendNewer(timeline: Timeline, page: HistoryPage): Timeline {
  return {
    ...timeline,
    items: inOrder(timeline, unique([...timeline.items, ...page.items])),
    hasNewer: page.has_newer,
    positions: page.positions,
    realtimeSnapshot: page.realtimeSnapshot,
  }
}

/** The anchor to page backwards from when the newest page is beyond the loaded window. */
export function latestGap(timeline: Timeline, page: HistoryPage): Message | undefined {
  const last = timeline.items.findLast((item) => !isOutgoing(item))
  const first = page.items[0]
  return last && first && page.has_older && compare(timeline, first, last) > 0 ? first : undefined
}

/** Joins the newest page to the loaded history when the pages meet. */
export function mergeLatest(timeline: Timeline, page: HistoryPage): Timeline {
  if (latestGap(timeline, page)) {
    return {
      ...timeline,
      ...fromPage(page),
      items: [...page.items, ...timeline.items.filter(isOutgoing)],
    }
  }
  const oldest = timeline.items.find((item) => !isOutgoing(item))
  const first = page.items[0]
  return {
    ...appendNewer(timeline, page),
    hasOlder:
      oldest && (!first || compare(timeline, oldest, first) < 0)
        ? timeline.hasOlder
        : page.has_older,
  }
}

/** A message created or changed: inserted in order, or replaced where it is. */
export function upsert(timeline: Timeline, message: Message): Timeline {
  const index = timeline.items.findIndex((item) => item.id === message.id)
  if (index !== -1) {
    const items = [...timeline.items]
    items[index] = { ...message, localKey: items[index]!.localKey }
    return { ...timeline, items }
  }
  // Sent from here and still on its way: its stand-in takes its place when the answer comes.
  const pending = timeline.items.some(
    (item) =>
      item.outgoing?.state === 'sending' &&
      item.author_id === message.author_id &&
      item.body === message.body &&
      item.thread_root_id === message.thread_root_id,
  )
  if (pending) return timeline
  const last = timeline.items.filter((item) => !isOutgoing(item)).at(-1)
  // Past the newest loaded message while newer ones are not loaded: it shows when they are.
  if (timeline.hasNewer && last && compare(timeline, message, last) > 0) return timeline
  const first = timeline.items[0]
  if (timeline.hasOlder && first && compare(timeline, message, first) < 0) return timeline
  return { ...timeline, items: inOrder(timeline, [...timeline.items, message]) }
}

/**
 * A deleted message: a placeholder where a thread hangs from it, gone otherwise.
 * `deletedAt` stands for the time of the event.
 */
export function markDeleted(timeline: Timeline, messageId: string, deletedAt: string): Timeline {
  const message = timeline.items.find((item) => item.id === messageId)
  if (!message) return timeline
  if (message.reply_count > 0) {
    return replace(timeline, messageId, (item) => ({
      ...item,
      body: null,
      attachments: [],
      reactions: [],
      mentions: [],
      deleted_at: item.deleted_at ?? deletedAt,
    }))
  }
  return { ...timeline, items: timeline.items.filter((item) => item.id !== messageId) }
}

export function replace(
  timeline: Timeline,
  messageId: string,
  change: (message: TimelineMessage) => TimelineMessage,
): Timeline {
  let changed = false
  const items = timeline.items.map((item) => {
    if (item.id !== messageId) return item
    changed = true
    return change(item)
  })
  return changed ? { ...timeline, items } : timeline
}

export function withThread(message: Message, summary: ThreadSummary): Message {
  return {
    ...message,
    reply_count: summary.reply_count,
    reply_user_ids: summary.reply_user_ids,
    last_reply_at: summary.last_reply_at,
  }
}

/** A reaction added or removed by someone, counted once per person and emoji. */
export function withReaction(
  message: Message,
  emoji: string,
  userId: string,
  added: boolean,
  customEmojiId: string | null = null,
): Message {
  const reactions = message.reactions.map((reaction) => ({ ...reaction }))
  const index = reactions.findIndex((reaction) => reaction.emoji === emoji)
  const reaction = reactions[index]
  if (added) {
    if (!reaction)
      reactions.push({
        emoji,
        count: 1,
        user_ids: [userId],
        names: [],
        custom_emoji_id: customEmojiId,
      })
    else if (!reaction.user_ids.includes(userId)) {
      reaction.user_ids = [...reaction.user_ids, userId]
      reaction.count += 1
    }
  } else if (reaction?.user_ids.includes(userId)) {
    reaction.user_ids = reaction.user_ids.filter((id) => id !== userId)
    reaction.count = Math.max(0, reaction.count - 1)
    if (reaction.count === 0) reactions.splice(index, 1)
  }
  return { ...message, reactions }
}

// --- Messages being sent ----------------------------------------------------

export function addOutgoing(timeline: Timeline, message: TimelineMessage): Timeline {
  return { ...timeline, items: [...timeline.items, message] }
}

/** The server has the message: it takes the place of its stand-in, once. */
export function settleOutgoing(timeline: Timeline, clientId: string, message: Message): Timeline {
  const items = timeline.items
    .filter((item) => item.id !== message.id)
    .map((item) =>
      item.outgoing?.clientId === clientId ? { ...message, localKey: clientId } : item,
    )
  return { ...timeline, items: inOrder(timeline, items) }
}

export function failOutgoing(timeline: Timeline, clientId: string, error: unknown): Timeline {
  return {
    ...timeline,
    items: timeline.items.map((item) =>
      item.outgoing?.clientId === clientId
        ? { ...item, outgoing: { ...item.outgoing, state: 'failed', error } }
        : item,
    ),
  }
}

export function retryOutgoing(timeline: Timeline, clientId: string): Timeline {
  return {
    ...timeline,
    items: timeline.items.map((item) =>
      item.outgoing?.clientId === clientId
        ? { ...item, outgoing: { ...item.outgoing, state: 'sending', error: undefined } }
        : item,
    ),
  }
}

export function dropOutgoing(timeline: Timeline, clientId: string): Timeline {
  return {
    ...timeline,
    items: timeline.items.filter((item) => item.outgoing?.clientId !== clientId),
  }
}

// --- Threads ----------------------------------------------------------------

/** A thread kept as a timeline of its replies, with its first message apart. */
export interface ThreadState extends Timeline {
  root: Message
  following: boolean
}

export function threadFrom(thread: Thread): ThreadState {
  return {
    root: thread.root,
    following: thread.following,
    items: thread.replies,
    hasOlder: thread.has_older,
    hasNewer: thread.has_newer,
  }
}

/** Applies a change made for timelines to a thread, root included. */
export function inThread(
  state: ThreadState,
  change: (timeline: Timeline) => Timeline,
  rootChange?: (root: Message) => Message,
): ThreadState {
  const next = change(state)
  return {
    ...state,
    ...next,
    root: rootChange ? rootChange(state.root) : state.root,
  }
}

/** The newest message of the person in a timeline that they may still edit. */
export function lastOwn(timeline: Timeline | undefined, userId: string): Message | undefined {
  if (!timeline) return undefined
  for (let index = timeline.items.length - 1; index >= 0; index -= 1) {
    const item = timeline.items[index]!
    if (item.outgoing || item.deleted_at) continue
    if (item.author_id === userId) return item
  }
  return undefined
}
