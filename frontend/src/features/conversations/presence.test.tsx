import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import * as realtime from '@/api/RealtimeProvider'
import { usePresence } from './api'

it('clears an expired connection without a presence event on the open stream', async () => {
  vi.useFakeTimers()
  const connection = vi.spyOn(realtime, 'useRealtimeStatus').mockReturnValue('open')
  const client = new QueryClient()
  let online = true
  vi.stubGlobal('fetch', async () =>
    Response.json(
      online
        ? [{ user_id: 'peer', presence: 'online', status: null, notifications_paused_until: null }]
        : [],
    ),
  )
  const { result, unmount } = renderHook(() => usePresence('workspace'), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
  try {
    await act(() => vi.advanceTimersByTimeAsync(100))
    expect(result.current.data?.[0]?.presence).toBe('online')
    online = false
    await act(() => vi.advanceTimersByTimeAsync(5 * 60_000 + 100))
    expect(result.current.data).toEqual([])
  } finally {
    unmount()
    client.clear()
    connection.mockRestore()
    vi.unstubAllGlobals()
    vi.useRealTimers()
  }
})
