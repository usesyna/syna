import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { usePagedFeed } from './usePagedFeed'

it('polls just the first offset with older pages open and discards them if its boundary moves', async () => {
  vi.useFakeTimers()
  const client = new QueryClient()
  let revision = 0
  const fetchPage = vi.fn(async (offset: number) => [String(offset + revision)])
  const { result, unmount } = renderHook(
    () =>
      usePagedFeed(
        ['tasks'],
        fetchPage,
        () => true,
        (page) => page[0],
      ),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  )
  async function advance(ms: number) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  }
  try {
    await advance(10)
    for (let page = 1; page < 10; page++) {
      act(() => result.current.loadMore!())
      await advance(10)
    }
    expect(result.current.pages).toHaveLength(10)
    fetchPage.mockClear()
    await advance(60_000)
    expect(fetchPage.mock.calls.map(([offset]) => offset)).toEqual([0])
    expect(result.current.pages).toHaveLength(10)
    revision++
    await advance(60_000)
    expect(result.current.pages).toEqual([['1']])
  } finally {
    unmount()
    client.clear()
    vi.useRealTimers()
  }
})
