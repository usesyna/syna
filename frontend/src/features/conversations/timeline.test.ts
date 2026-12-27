import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { createElement } from 'react'
import type { ReactNode } from 'react'
import { type Mock, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import type { Message } from './api'
import { globalKeys } from './global/api'
import {
  addOutgoing,
  failOutgoing,
  markDeleted,
  mergeLatest,
  prependOlder,
  settleOutgoing,
  upsert,
  withReaction,
} from './timeline'
import type { Timeline, TimelineMessage } from './timeline'
import { buildRows } from './view/rows'
import { useTimeline } from './view/useTimeline'

function message(seq: number, overrides: Partial<Message> = {}): Message {
  return {
    id: `m${seq}`,
    from_global: false,
    conversation_id: 'c',
    seq,
    author_id: 'ada',
    author_kind: 'person',
    integration: null,
    imported_from: null,
    call: null,
    link_previews: [],
    body: `message ${seq}`,
    mentions: [],
    thread_root_id: null,
    broadcast: false,
    reply_count: 0,
    reply_user_ids: [],
    last_reply_at: null,
    reactions: [],
    poll: null,
    buttons: null,
    attachments: [],
    created_at: `2026-11-17T09:${String(seq).padStart(2, '0')}:00Z`,
    edited_at: null,
    deleted_at: null,
    pinned_at: null,
    pinned_by_id: null,
    system: null,
    withheld: false,
    withheld_reason: null,
    ...overrides,
  }
}

const timeline = (items: TimelineMessage[], extra: Partial<Timeline> = {}): Timeline => ({
  items,
  hasOlder: false,
  hasNewer: false,
  ...extra,
})

describe('timeline', () => {
  it('inserts new messages in order and replaces known ones', () => {
    let state = timeline([message(1), message(3)])
    state = upsert(state, message(2))
    expect(state.items.map((item) => item.seq)).toEqual([1, 2, 3])
    state = upsert(state, message(2, { body: 'edited' }))
    expect(state.items[1]!.body).toBe('edited')
  })

  it('leaves out what lies beyond the loaded window', () => {
    const state = timeline([message(10), message(11)], { hasNewer: true, hasOlder: true })
    expect(upsert(state, message(12))).toBe(state)
    expect(upsert(state, message(2))).toBe(state)
  })

  it('keeps older pages in order', () => {
    const state = prependOlder(timeline([message(5)], { hasOlder: true }), {
      items: [message(3), message(4)],
      has_older: false,
      has_newer: false,
    })
    expect(state.items.map((item) => item.seq)).toEqual([3, 4, 5])
    expect(state.hasOlder).toBe(false)
  })

  it('starts again from the newest page when it does not join what is loaded', () => {
    const state = mergeLatest(timeline([message(1), message(2)]), {
      items: [message(80), message(81)],
      has_older: true,
      has_newer: false,
    })
    expect(state.items.map((item) => item.seq)).toEqual([80, 81])
    const joined = mergeLatest(timeline([message(1), message(2)]), {
      items: [message(2), message(3)],
      has_older: true,
      has_newer: false,
    })
    expect(joined.items.map((item) => item.seq)).toEqual([1, 2, 3])
  })

  it('keeps a cached permalink window and fills the gap on mount', async () => {
    const client = new QueryClient()
    const key = globalKeys.timeline('c', 'c')
    client.setQueryData(key, {
      ...timeline([message(1), message(2)], { hasNewer: true }),
      sourceIds: ['c'],
    })
    // The type of every answer of the API is more than the compiler follows here.
    const fetch = vi.spyOn(api, 'GET') as unknown as Mock
    fetch.mockResolvedValueOnce({
      data: { items: [message(4), message(5)], has_older: true, has_newer: false },
      response: new Response(),
    })
    fetch.mockResolvedValueOnce({
      data: { items: [message(2), message(3)], has_older: true, has_newer: true },
      response: new Response(),
    })
    try {
      const mount = () =>
        renderHook(() => useTimeline('c', 'c'), {
          wrapper: ({ children }: { children: ReactNode }) =>
            createElement(QueryClientProvider, { client }, children),
        })
      const permalink = mount()
      await waitFor(() => expect(permalink.result.current.query.data?.hasNewer).toBe(false))
      expect(permalink.result.current.query.data?.items.map((item) => item.id)).toEqual([
        'm1',
        'm2',
        'm3',
        'm4',
        'm5',
      ])
      permalink.unmount()

      const reopened = mount()
      expect(reopened.result.current.query.isFetching).toBe(false)
      expect(fetch).toHaveBeenCalledTimes(2)
      reopened.unmount()
    } finally {
      fetch.mockRestore()
    }
  })

  it('keeps a deleted message with a thread as a placeholder', () => {
    const state = timeline([message(1, { reply_count: 2 }), message(2)])
    const next = markDeleted(markDeleted(state, 'm1', 'now'), 'm2', 'now')
    expect(next.items).toHaveLength(1)
    expect(next.items[0]!.body).toBeNull()
    expect(next.items[0]!.deleted_at).toBe('now')
  })

  it('counts a reaction once per person', () => {
    let item = withReaction(message(1), '🎉', 'ada', true)
    item = withReaction(item, '🎉', 'ada', true)
    item = withReaction(item, '🎉', 'bob', true)
    expect(item.reactions).toEqual([
      { emoji: '🎉', count: 2, user_ids: ['ada', 'bob'], names: [], custom_emoji_id: null },
    ])
    item = withReaction(withReaction(item, '🎉', 'ada', false), '🎉', 'bob', false)
    expect(item.reactions).toEqual([])
  })

  it('replaces the stand-in of a sent message in place, once', () => {
    const stand: TimelineMessage = {
      ...message(999, { id: 'local-1', body: 'hi' }),
      outgoing: {
        clientId: 'local-1',
        attemptId: 'a',
        state: 'sending',
        attachmentIds: [],
        broadcast: false,
      },
    }
    let state = addOutgoing(timeline([message(1)]), stand)
    // The event arrives before the answer: the stand-in keeps the place.
    state = upsert(state, message(2, { body: 'hi' }))
    expect(state.items.map((item) => item.id)).toEqual(['m1', 'local-1'])
    state = settleOutgoing(state, 'local-1', message(2, { body: 'hi' }))
    expect(state.items.map((item) => [item.id, item.localKey])).toEqual([
      ['m1', undefined],
      ['m2', 'local-1'],
    ])
    const failed = failOutgoing(
      addOutgoing(state, {
        ...stand,
        id: 'local-2',
        outgoing: { ...stand.outgoing!, clientId: 'local-2' },
      }),
      'local-2',
      'boom',
    )
    expect(failed.items.at(-1)!.outgoing!.state).toBe('failed')
  })
})

describe('rows', () => {
  it('separates days, marks the first unread message and groups close messages', () => {
    const rows = buildRows(
      [
        message(1, { created_at: '2026-11-16T09:00:00Z' }),
        message(2, { created_at: '2026-11-17T09:00:00Z' }),
        message(3, { created_at: '2026-11-17T09:01:00Z' }),
        message(4, { created_at: '2026-11-17T09:02:00Z', author_id: 'bob' }),
        message(5, { created_at: '2026-11-17T09:03:00Z', author_id: 'bob' }),
      ],
      {
        complete: true,
        unreadAfter: 3,
        me: 'ada',
        joins: [{ userId: 'bob', at: '2026-11-17T09:01:30Z' }],
        dayOf: (iso) => iso.slice(0, 10),
      },
    )
    expect(
      rows.map((row) =>
        row.kind === 'message' ? `${row.key}${row.grouped ? '+' : ''}` : row.kind,
      ),
    ).toEqual(['start', 'day', 'm1', 'day', 'm2', 'm3+', 'joined', 'new', 'm4', 'm5+'])
  })

  const system = (seq: number, event: Partial<NonNullable<Message['system']>> = {}) =>
    message(seq, {
      author_id: null,
      author_kind: 'system',
      body: null,
      system: {
        event: 'member.joined',
        actor_id: 'bob',
        user_id: 'bob',
        from: null,
        to: null,
        ...event,
      },
    })
  const options = {
    complete: true,
    unreadAfter: null,
    me: 'ada',
    joins: [],
    dayOf: (iso: string) => iso.slice(0, 10),
  }
  const shape = (rows: ReturnType<typeof buildRows>) =>
    rows.map((row) => (row.kind === 'message' ? `${row.key}${row.grouped ? '+' : ''}` : row.kind))

  it('counts a reply also sent to the channel once among what is new', () => {
    const items = [
      message(1, { author_id: 'bob' }),
      message(2, { author_id: 'bob', reply_count: 2 }),
      message(3, { author_id: 'bob', thread_root_id: 'm2', broadcast: true }),
      message(4, { author_id: 'bob', thread_root_id: 'm1', broadcast: true }),
    ]
    const line = buildRows(items, { ...options, unreadAfter: 1 }).find((row) => row.kind === 'new')
    // The message, its two replies, and the reply to a message read before.
    expect(line).toMatchObject({ since: 'm2', count: 4 })
  })

  it('shows the author again on the first message after a system line', () => {
    expect(shape(buildRows([message(1), system(2), message(3)], options))).toEqual([
      'start',
      'day',
      'm1',
      'm2',
      'm3',
    ])
  })

  it('never counts as new the history that comes from Slack', () => {
    const old = { author_id: 'bob', imported_from: 'slack' as const }
    const items = [
      message(1),
      message(2, { ...old, reply_count: 3 }),
      message(3, old),
      message(4, { author_id: 'bob' }),
    ]
    const rows = buildRows(items, { ...options, unreadAfter: 1 })
    expect(shape(rows)).toEqual(['start', 'day', 'm1', 'm2', 'm3+', 'new', 'm4'])
    expect(rows.find((row) => row.kind === 'new')).toMatchObject({ since: 'm4', count: 1 })
    expect(shape(buildRows(items.slice(0, 3), { ...options, unreadAfter: 1 }))).not.toContain('new')
    const later = [message(1), message(2, { author_id: 'bob' }), message(3, old)]
    const line = buildRows(later, { ...options, unreadAfter: 1 }).find((row) => row.kind === 'new')
    expect(line).toMatchObject({ since: 'm2', count: 1 })
  })

  it('starts the unread messages after the system lines, which are never unread', () => {
    const rows = buildRows([message(1), system(2), message(3, { author_id: 'bob' })], {
      ...options,
      unreadAfter: 1,
    })
    expect(shape(rows)).toEqual(['start', 'day', 'm1', 'm2', 'new', 'm3'])
    expect(rows.find((row) => row.kind === 'new')).toMatchObject({ since: 'm3', count: 1 })
  })

  it('draws a join once when a system line already records it', () => {
    const rows = buildRows([message(1), system(2), message(3)], {
      ...options,
      joins: [
        { userId: 'bob', at: '2026-11-17T09:02:00Z' },
        { userId: 'eve', at: '2026-11-17T09:02:30Z' },
      ],
    })
    expect(rows.filter((row) => row.kind === 'joined')).toMatchObject([{ userIds: ['eve'] }])
  })
})
