import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { PropsWithChildren } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { useInbox, useInboxCounts } from '@/features/inbox/api'
import { useNotificationCounts } from '@/features/notifications/api'
import { homeFeedQuery } from './api'

afterEach(() => vi.unstubAllGlobals())

it('counts what waits once home is there, and goes on while it is read again', async () => {
  const asked: string[] = []
  let answer: () => void = () => {}
  vi.stubGlobal('fetch', async (request: Request) => {
    const { pathname } = new URL(request.url)
    asked.push(pathname.replace('/api/v1/', ''))
    if (pathname.endsWith('/me/home')) await new Promise<void>((resolve) => (answer = resolve))
    return Response.json([])
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [{ id: 'w', role: 'owner' }] })
  void client.prefetchQuery(homeFeedQuery('ada'))
  const { unmount } = renderHook(() => [useInboxCounts(), useInbox('w'), useNotificationCounts()], {
    wrapper: ({ children }: PropsWithChildren) => (
      <QueryClientProvider client={client}>
        <MemoryRouter>{children}</MemoryRouter>
      </QueryClientProvider>
    ),
  })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(asked).toEqual(['me/home'])
  answer()
  await waitFor(() =>
    expect(asked.toSorted()).toEqual(['me/home', 'me/inbox/counts', 'notifications/counts']),
  )
  void client.refetchQueries({ queryKey: ['home'] })
  await client.invalidateQueries({ queryKey: ['notifications'] })
  expect(asked.filter((path) => path === 'notifications/counts')).toHaveLength(2)
  unmount()
  client.clear()
})
