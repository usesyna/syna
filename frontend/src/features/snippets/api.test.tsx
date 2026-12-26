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

let focused = false

function find() {
  focused = false
  const client = new QueryClient()
  const editor = { isFocused: () => focused }
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return renderHook(() => useFindSnippets(editor), { wrapper }).result.current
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
  await act(() => vi.advanceTimersByTimeAsync(150))
  expect(await found).toEqual([])
})

test('snippets are read as soon as somebody starts to write, before any menu', async () => {
  vi.useFakeTimers()
  const get = vi
    .spyOn(api, 'GET')
    .mockResolvedValue({ data: [{ id: 's1' }], response: new Response() } as never)
  find()
  document.dispatchEvent(new FocusEvent('focusin'))
  await act(() => vi.advanceTimersByTimeAsync(0))
  expect(get).not.toHaveBeenCalled()
  focused = true
  document.dispatchEvent(new FocusEvent('focusin'))
  await act(() => vi.advanceTimersByTimeAsync(0))
  expect(get).toHaveBeenCalledOnce()
})
