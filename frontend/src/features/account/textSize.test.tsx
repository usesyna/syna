import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import { Toaster } from '@/lib/toast'
import { useSyncTextSize, useTextSize } from './textSize'

const ME = { user: { text_size: 110 }, workspaces: [], workspaces_requiring_two_step: [] }

function setup(me: unknown = ME) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  queryClient.setQueryData(queryKeys.me, me)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>
      <Toaster>{children}</Toaster>
    </QueryClientProvider>
  )
  return wrapper
}

afterEach(() => {
  vi.unstubAllGlobals()
  document.documentElement.style.fontSize = ''
  localStorage.clear()
})

describe('useSyncTextSize', () => {
  it('applies the size saved in the account', () => {
    renderHook(() => useSyncTextSize(), { wrapper: setup() })
    expect(document.documentElement.style.fontSize).toBe('110%')
  })
})

describe('useTextSize', () => {
  it('applies the size at once and saves it with the account', async () => {
    const send = vi.fn<typeof fetch>().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ ...ME, user: { text_size: 125 } }), {
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    )
    vi.stubGlobal('fetch', send)
    const { result } = renderHook(() => useTextSize(), { wrapper: setup() })
    expect(result.current[0]).toBe(110)

    act(() => result.current[1](125))
    expect(document.documentElement.style.fontSize).toBe('125%')
    await waitFor(() => expect(result.current[0]).toBe(125))
    const request = send.mock.calls[0]![0] as Request
    expect(request.method).toBe('PATCH')
    expect(await request.json()).toEqual({ text_size: 125 })
  })

  it('goes back to the saved size when it cannot be saved', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof fetch>().mockImplementation(() =>
        Promise.resolve(
          new Response(JSON.stringify({ detail: 'no' }), {
            status: 500,
            headers: { 'Content-Type': 'application/json' },
          }),
        ),
      ),
    )
    const { result } = renderHook(() => useTextSize(), { wrapper: setup() })
    act(() => result.current[1](90))
    await waitFor(() => expect(document.documentElement.style.fontSize).toBe('110%'))
    expect(result.current[0]).toBe(110)
  })
})
