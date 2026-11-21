import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import { askKeys, useConversations, useStarterTopic } from './api'
import { scopeFromParams, starterTopicScope } from './scope'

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

describe('useStarterTopic', () => {
  it('waits for a project deep link to resolve before fetching a page', async () => {
    const topic = { page_id: 'p1-page', title: 'Project release plan' }
    const send = vi.fn<typeof fetch>().mockImplementation(async () => Response.json(topic))
    vi.stubGlobal('fetch', send)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const workspace = { id: 'w1' } as Workspace
    client.setQueryData(askKeys.starterTopic({ workspace_id: workspace.id }), {
      page_id: 'other-page',
      title: 'Page from another project',
    })
    const params = new URLSearchParams('project=release')
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const { result, rerender } = renderHook(
      ({ projects }: { projects?: Project[] }) =>
        useStarterTopic(starterTopicScope(params, scopeFromParams(params, projects), workspace)),
      { wrapper, initialProps: {} },
    )

    expect(result.current.fetchStatus).toBe('idle')
    expect(result.current.data).toBeUndefined()
    expect(send).not.toHaveBeenCalled()

    rerender({ projects: [{ id: 'p1', slug: 'release', name: 'Release' } as Project] })
    await waitFor(() => expect(result.current.data).toEqual(topic))
    expect(send).toHaveBeenCalledTimes(1)
    const url = new URL((send.mock.calls[0]![0] as Request).url)
    expect([...url.searchParams]).toEqual([
      ['workspace_id', 'w1'],
      ['project_id', 'p1'],
    ])
  })
})
