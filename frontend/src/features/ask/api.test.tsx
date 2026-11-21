import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { askKeys, useConversations } from './api'

afterEach(() => vi.unstubAllGlobals())

function page() {
  return new Response(JSON.stringify({ items: [], total: 0 }), {
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('useConversations', () => {
  it('asks the server for the conversations of the chosen workspace', async () => {
    const send = vi.fn<typeof fetch>().mockImplementation(() => Promise.resolve(page()))
    vi.stubGlobal('fetch', send)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const { result, rerender } = renderHook(
      ({ workspace }: { workspace?: string }) => useConversations('', workspace),
      { wrapper, initialProps: {} },
    )
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    rerender({ workspace: 'w2' })
    await waitFor(() => expect(send).toHaveBeenCalledTimes(2))

    const urls = send.mock.calls.map(([request]) => new URL((request as Request).url))
    expect(urls.map((url) => url.searchParams.get('workspace_id'))).toEqual([null, 'w2'])
    // Each filter is a list of its own, not a part of the latest conversations.
    await waitFor(() =>
      expect(client.getQueryData([...askKeys.conversations, { q: '', workspaceId: 'w2' }])).toEqual(
        { items: [], total: 0 },
      ),
    )
  })
})
