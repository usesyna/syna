import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it } from 'vitest'
import { useProgress, useRecordProgress } from './progress'

afterEach(() => localStorage.clear())

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient()
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [] })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

it('notes browsing and opening apart, for the person and the workspace', () => {
  renderHook(() => useRecordProgress('studio', 'browsed'), { wrapper })
  expect(renderHook(() => useProgress('ada', 'studio', 'browsed')).result.current).toBe(true)
  expect(renderHook(() => useProgress('ada', 'studio', 'opened')).result.current).toBe(false)
  expect(renderHook(() => useProgress('ada', 'other', 'browsed')).result.current).toBe(false)
  expect(renderHook(() => useProgress('grace', 'studio', 'browsed')).result.current).toBe(false)
})

it('waits for the screen to load before noting that it opened', () => {
  const view = renderHook(({ ready }) => useRecordProgress('studio', 'opened', ready), {
    wrapper,
    initialProps: { ready: false },
  })
  expect(renderHook(() => useProgress('ada', 'studio', 'opened')).result.current).toBe(false)
  view.rerender({ ready: true })
  expect(renderHook(() => useProgress('ada', 'studio', 'opened')).result.current).toBe(true)
})
