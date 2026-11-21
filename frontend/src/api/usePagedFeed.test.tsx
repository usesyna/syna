import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { usePagedFeed } from './usePagedFeed'

it('polls just the first page and drops older pages when the revision changes', async () => {
  vi.useFakeTimers()
  const client = new QueryClient()
  const rows = ['a', 'b', 'c', 'd']
  const fetchPage = vi.fn(async (cursor?: string) => {
    const next = rows.find((row) => cursor === undefined || row > cursor)
    return {
      rows: next ? [next] : [],
      revision: rows.join(''),
      next_cursor: next === rows.at(-1) ? null : next,
    }
  })
  const { result, unmount } = renderHook(() => usePagedFeed(['tasks'], fetchPage), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
  async function advance(ms: number) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  }
  try {
    await advance(10)
    act(() => result.current.loadMore!())
    await advance(10)
    expect(result.current.pages.flatMap((page) => page.rows)).toEqual(['a', 'b'])
    fetchPage.mockClear()
    await advance(60_000)
    expect(fetchPage.mock.calls.map(([cursor]) => cursor)).toEqual([undefined])
    expect(result.current.pages.flatMap((page) => page.rows)).toEqual(['a', 'b'])
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['tasks'] })
    })
    expect(fetchPage.mock.calls.map(([cursor]) => cursor)).toEqual([undefined, undefined])
    fetchPage.mockClear()
    rows.splice(1, 1)
    await advance(60_000)
    await advance(10)
    expect(fetchPage.mock.calls.map(([cursor]) => cursor)).toEqual([undefined])
    expect(result.current.pages.flatMap((page) => page.rows)).toEqual(['a'])
    act(() => result.current.loadMore!())
    await advance(10)
    act(() => result.current.loadMore!())
    await advance(10)
    expect(fetchPage.mock.calls.map(([cursor]) => cursor)).toEqual([undefined, 'a', 'c'])
    expect(result.current.pages.flatMap((page) => page.rows)).toEqual(['a', 'c', 'd'])
  } finally {
    unmount()
    client.clear()
    vi.useRealTimers()
  }
})

it('refreshes from page one when a continuation sees a newer revision before the next poll', async () => {
  vi.useFakeTimers()
  const client = new QueryClient()
  let revision = 'old'
  const fetchPage = vi.fn(async (cursor?: string) => ({
    revision,
    rows: [cursor ? 'later' : revision],
    next_cursor: cursor ? null : 'after-first',
  }))
  const { result, unmount } = renderHook(() => usePagedFeed(['inbox'], fetchPage), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
  try {
    await act(() => vi.advanceTimersByTimeAsync(10))
    expect(result.current.pages.flatMap((page) => page.rows)).toEqual(['old'])
    revision = 'new'
    act(() => result.current.loadMore!())
    await act(() => vi.advanceTimersByTimeAsync(10))
    await act(() => vi.advanceTimersByTimeAsync(10))
    expect(fetchPage.mock.calls.map(([cursor]) => cursor)).toEqual([
      undefined,
      'after-first',
      undefined,
    ])
    expect(result.current.pages.flatMap((page) => page.rows)).toEqual(['new'])
  } finally {
    unmount()
    client.clear()
    vi.useRealTimers()
  }
})
