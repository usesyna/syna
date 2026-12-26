import type { TimelineMessage } from '../timeline'
import { sameAuthor } from '../message/author'

/*
 * The rows of a conversation as the list draws them: messages, the day they
 * were written, where the unread ones start, and who joined.
 */

export type Row =
  | { kind: 'start'; key: string }
  | { kind: 'older'; key: string }
  | { kind: 'day'; key: string; date: string }
  /** Where the new messages start: the first one, and how many follow from others. */
  | { kind: 'new'; key: string; since: string; count: number }
  | { kind: 'joined'; key: string; userIds: string[]; at: string }
  | { kind: 'message'; key: string; message: TimelineMessage; grouped: boolean }

// Messages of one person closer than this read as one block.
const GROUP_MS = 5 * 60_000
// Joins this close together read as one line.
const JOINS_MS = 60_000

export interface Join {
  userId: string
  at: string
}

interface RowOptions {
  /** True when the first loaded message is the first of the conversation. */
  complete: boolean
  /** Messages after this sequence, by others, are new to the person. */
  unreadAfter: number | null | Record<string, number | null>
  me: string
  joins: Join[]
  /** The day of a date in the person's time zone, such as 2026-11-17. */
  dayOf: (iso: string) => string
}

export function buildRows(items: TimelineMessage[], options: RowOptions): Row[] {
  const rows: Row[] = []
  // Older messages load in place of this row, which keeps its height meanwhile.
  rows.push(options.complete ? { kind: 'start', key: 'start' } : { kind: 'older', key: 'older' })
  const first = items[0]
  // Joins the history records as system lines, drawn by those lines.
  const recorded = items.filter(
    (item) => item.system?.event === 'member.joined' || item.system?.event === 'member.added',
  )
  const joins = options.joins
    .filter((join) => options.complete || (first && join.at >= first.created_at))
    .filter(
      (join) =>
        !recorded.some(
          (item) =>
            item.system!.user_id === join.userId &&
            Math.abs(Date.parse(item.created_at) - Date.parse(join.at)) < JOINS_MS,
        ),
    )
    .sort((a, b) => a.at.localeCompare(b.at))

  let day: string | null = null
  let previous: TimelineMessage | null = null
  let marked = false
  let joinIndex = 0

  const pushDay = (iso: string) => {
    const next = options.dayOf(iso)
    if (next !== day) {
      day = next
      rows.push({ kind: 'day', key: `day-${next}`, date: iso })
      previous = null
    }
  }

  const flushJoins = (until: string | null) => {
    while (joinIndex < joins.length && (until === null || joins[joinIndex]!.at <= until)) {
      const start = joins[joinIndex]!
      const group = [start]
      joinIndex += 1
      while (
        joinIndex < joins.length &&
        (until === null || joins[joinIndex]!.at <= until) &&
        Date.parse(joins[joinIndex]!.at) - Date.parse(group.at(-1)!.at) < JOINS_MS
      ) {
        group.push(joins[joinIndex]!)
        joinIndex += 1
      }
      pushDay(start.at)
      rows.push({
        kind: 'joined',
        key: `joined-${start.userId}-${start.at}`,
        userIds: group.map((join) => join.userId),
        at: start.at,
      })
      previous = null
    }
  }

  for (const message of items) {
    if (!message.outgoing) flushJoins(message.created_at)
    pushDay(message.created_at)
    const unreadAfter =
      typeof options.unreadAfter === 'object' && options.unreadAfter !== null
        ? (options.unreadAfter[message.conversation_id] ?? null)
        : options.unreadAfter
    const isNew =
      !marked &&
      unreadAfter !== null &&
      !message.outgoing &&
      !message.system &&
      // The history of Slack takes its place by date, behind what was read or not.
      !message.imported_from &&
      message.seq > unreadAfter &&
      message.author_id !== options.me
    if (isNew) {
      marked = true
      rows.push({ kind: 'new', key: 'new', since: message.id, count: 0 })
      previous = null
    }
    const last = previous as TimelineMessage | null
    const grouped = Boolean(
      last &&
      last.conversation_id === message.conversation_id &&
      sameAuthor(last, message) &&
      !last.deleted_at &&
      !message.deleted_at &&
      !message.broadcast &&
      !last.broadcast &&
      Date.parse(message.created_at) - Date.parse(last.created_at) < GROUP_MS,
    )
    rows.push({ kind: 'message', key: message.localKey ?? message.id, message, grouped })
    previous = message
  }
  flushJoins(null)
  const start = rows.findIndex((row) => row.kind === 'new')
  const line = rows[start]
  if (line?.kind === 'new') {
    const roots = new Set<string>()
    for (const row of rows.slice(start)) {
      if (row.kind !== 'message' || row.message.system || row.message.imported_from) continue
      roots.add(row.message.id)
      // A reply also sent to the channel is already among the replies of its message.
      if (row.message.thread_root_id && roots.has(row.message.thread_root_id)) continue
      // Replies to a new message are new as well.
      line.count += (row.message.author_id === options.me ? 0 : 1) + row.message.reply_count
    }
  }
  return rows
}
