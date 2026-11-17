import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import { useWorkspaceZone } from './useZone'

afterEach(() => vi.unstubAllGlobals())

describe('useWorkspaceZone', () => {
  it('reads the zone from the workspace, without asking for the admin settings', () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    const client = new QueryClient()
    client.setQueryData(queryKeys.me, {
      user: { id: 'u1' },
      workspaces: [{ id: 'w1', role: 'viewer', time_zone: 'Europe/Rome' }],
    })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const { result } = renderHook(() => useWorkspaceZone('w1'), { wrapper })
    expect(result.current).toEqual({ zone: 'Europe/Rome', fromWorkspace: true })
    expect(fetch).not.toHaveBeenCalledWith(expect.stringContaining('/settings'), expect.anything())
  })
})
