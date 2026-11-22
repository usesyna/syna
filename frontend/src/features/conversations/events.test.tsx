import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import type { RealtimeFrame } from '@/api/realtime'
import { useRealtime } from '@/api/RealtimeProvider'
import { useConversations } from './api'
import { useMessagingEvents } from './events'
import { useGlobalConversations } from './global/api'

vi.mock('@/api/RealtimeProvider', () => ({ useRealtime: vi.fn() }))

it('keeps newer HTTP unread counts during startup replay and refreshes counts after deletion', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const at = (position: number) => `2026-11-22T10:00:00.00000${position}+00:00`
  let deleted = false
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async (request) => {
    const url = new URL((request as Request).url)
    const fresh = url.pathname.includes('/fresh/')
    return Response.json(
      [{ id: 'dm', membership: { unread_count: 0, last_read_seq: 0, mention_count: 0 } }],
      { headers: { 'Syna-Realtime-Snapshot': at(fresh || deleted ? 3 : 1) } },
    )
  })
  const receive = (type: string, position: number, data: unknown) => {
    const frame: RealtimeFrame = {
      type,
      seq: `cursor-${position}`,
      at: at(position),
      workspace_id: null,
      data,
    }
    act(() => {
      vi.mocked(useRealtime).mock.calls.findLast(([name]) => name === type)![1](data, frame)
    })
  }

  const { result, unmount } = renderHook(
    () => {
      useMessagingEvents('fresh', 'recipient')
      const fresh = useConversations('fresh')
      const older = useConversations('older')
      return [fresh.data?.[0]?.membership?.unread_count, older.data?.[0]?.membership?.unread_count]
    },
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  )
  try {
    await waitFor(() => expect(result.current).toEqual([0, 0]))
    receive('read.updated', 2, {
      conversation_id: 'dm',
      unread_count: 1,
      last_read_seq: 0,
      mention_count: 0,
    })
    await waitFor(() => expect(result.current).toEqual([0, 1]))
    deleted = true
    receive('message.deleted', 3, {
      conversation_id: 'dm',
      message_id: 'message',
      thread_root_id: null,
    })
    await waitFor(() => expect(result.current).toEqual([0, 0]))
    expect(fetch).toHaveBeenCalledTimes(3)
  } finally {
    unmount()
    fetch.mockRestore()
    vi.mocked(useRealtime).mockClear()
  }
})

it('keeps a deleted DM out of the global unread list during startup replay', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const filters = { unread_only: true }
  const at = (position: number) => `2026-11-22T10:00:00.00000${position}+00:00`
  let items: { conversation: { id: string }; unread_count: number }[] = []
  let snapshot = at(3)
  const fetch = vi
    .spyOn(globalThis, 'fetch')
    .mockImplementation(async () =>
      Response.json(
        { items, next_cursor: null },
        { headers: { 'Syna-Realtime-Snapshot': snapshot } },
      ),
    )
  const receiveUnread = (position: number) => {
    const data = { conversation_id: 'dm', unread_count: 1, last_read_seq: 0, mention_count: 0 }
    const frame: RealtimeFrame = {
      type: 'read.updated',
      seq: `cursor-${position}`,
      at: at(position),
      workspace_id: null,
      data,
    }
    act(() => {
      vi.mocked(useRealtime).mock.calls.findLast(([type]) => type === frame.type)![1](data, frame)
    })
  }
  const { result, unmount } = renderHook(
    () => {
      useMessagingEvents('workspace', 'recipient')
      return useGlobalConversations(filters).data?.pages[0]?.items
    },
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  )
  try {
    await waitFor(() => expect(result.current).toEqual([]))
    vi.useFakeTimers()
    receiveUnread(2)
    await act(() => vi.advanceTimersByTimeAsync(120))
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(result.current).toEqual([])
    vi.useRealTimers()

    items = [{ conversation: { id: 'dm' }, unread_count: 1 }]
    snapshot = at(4)
    receiveUnread(4)
    await waitFor(() => expect(result.current).toEqual(items))
    expect(fetch).toHaveBeenCalledTimes(2)
  } finally {
    unmount()
    vi.useRealTimers()
    fetch.mockRestore()
    vi.mocked(useRealtime).mockClear()
  }
})
