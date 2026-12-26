import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import { api } from '@/api/client'
import { useFindSnippets } from './api'

vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ id: 'w1', role: 'editor' }),
}))
vi.mock('@/features/guests/access', () => ({ isGuest: () => false }))

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

function find() {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return renderHook(() => useFindSnippets(), { wrapper }).result.current
}

test('snippets are read when a menu asks for them, once', async () => {
  const get = vi
    .spyOn(api, 'GET')
    .mockResolvedValue({ data: [{ id: 's1' }], response: new Response() } as never)
  const findSnippets = find()
  expect(get).not.toHaveBeenCalled()
  expect(await findSnippets()).toEqual([{ id: 's1' }])
  await findSnippets()
  expect(get).toHaveBeenCalledOnce()
})

test('a menu does not wait for a server that does not answer', async () => {
  vi.useFakeTimers()
  vi.spyOn(api, 'GET').mockReturnValue(new Promise(() => {}) as never)
  const found = find()()
  await act(() => vi.advanceTimersByTimeAsync(800))
  expect(await found).toEqual([])
})
