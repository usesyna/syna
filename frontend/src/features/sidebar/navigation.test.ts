import { createElement, type PropsWithChildren } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import * as realtime from '@/api/RealtimeProvider'
import { describe, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import type { Conversation } from '@/features/conversations/api'
import { createWorkspaces } from './CreateDestination'
import { sidebarThreads, useSidebarContents } from './navigation'

const space = (id: string, role: Workspace['role'] = 'editor') =>
  ({ id, role, clearance_rank: 10, kind: 'company' }) as Workspace
const direct = (id: string, workspace_id: string, unread_count: number) =>
  ({
    id,
    workspace_id,
    kind: 'direct',
    participant_ids: ['me', 'peer'],
    created_at: id,
    membership: { unread_count },
  }) as Conversation

describe('sidebar scope', () => {
  const a = space('a', 'admin'),
    b = space('b'),
    guest = space('g', 'guest')
  it('combines readable direct conversations by person and excludes an inaccessible origin', () => {
    const sources = [direct('1', 'a', 2), direct('2', 'b', 3), direct('3', 'unknown', 100)]
    const entries = sidebarThreads([a, b, guest], sources, new Set(['1']), new Map(), 'me')
    expect(entries).toHaveLength(1)
    expect(entries[0]).toMatchObject({
      conversation: { id: '2' },
      favourite: true,
      unread: 5,
      common: [a, b],
    })
    expect(sidebarThreads([a, b, guest], sources, new Set(), new Map(), 'me', 'g')).toEqual([])
  })
  it('lists a direct conversation in another shared workspace and keeps channels in their own', () => {
    const dm = direct('1', 'a', 1)
    const channel = { ...direct('2', 'a', 4), kind: 'channel' as const }
    const entries = sidebarThreads(
      [a, b],
      [dm, channel],
      new Set(),
      new Map([['b', [{ user_id: 'peer', name: 'Peer' }]]]),
      'me',
      'b',
    )
    expect(entries.map((e) => e.conversation.id)).toEqual(['1'])
    expect(entries[0]?.common).toEqual([a, b])
  })
  it('only offers writable destinations appropriate to the kind', () => {
    const personal = { ...a, id: 'p', kind: 'personal' as const }
    const projects = [a, b, guest, personal].map(
      (w) =>
        ({
          workspace_id: w.id,
          default_level_rank: 10,
          role: w === b ? 'viewer' : 'editor',
        }) as Project,
    )
    expect(createWorkspaces('page', [a, b, guest, personal], projects)).toEqual([a, personal])
    expect(createWorkspaces('channel', [a, b, guest, personal], projects)).toEqual([a])
    expect(createWorkspaces('project', [a, b, guest, personal], projects)).toEqual([a, personal])
  })
})

it('refreshes conversations independently and drops access-dependent data before the next response', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const calls: string[] = []
  const subscription = vi.spyOn(realtime, 'useRealtime').mockImplementation(() => {})
  const spaces = Array.from({ length: 20 }, (_, i) => space(String(i)))
  let hold = false
  vi.stubGlobal('fetch', async (request: Request) => {
    calls.push(new URL(request.url).searchParams.get('section')!)
    if (hold) return new Promise<Response>(() => {})
    return Response.json({
      projects: [],
      favourites: [],
      conversations: [direct('dm', '0', 1)],
      participants: [],
    })
  })
  const { result, unmount } = renderHook(() => useSidebarContents(spaces, 'me'), {
    wrapper: ({ children }: PropsWithChildren) =>
      createElement(QueryClientProvider, { client }, children),
  })
  try {
    await waitFor(() => expect(result.current.threads).toHaveLength(1))
    expect(calls).toEqual(['navigation', 'conversations'])
    for (const type of ['message.created', 'read.updated']) {
      const signal = subscription.mock.calls.find(([name]) => name === type)![1]
      act(() => signal({}, { type, data: {}, workspace_id: '0', seq: null, at: null }))
      await waitFor(() => expect(client.isFetching()).toBe(0))
    }
    expect(calls).toEqual(['navigation', 'conversations', 'conversations', 'conversations'])
    hold = true
    const keys = [
      ['home', 'me'],
      ['inbox', 'me', 'feed'],
      ['tasks', 'me'],
      ['inbox', 'me', 'counts'],
      ['notifications', 'counts'],
      ['project-directory', 'me'],
    ]
    for (const key of keys) client.setQueryData(key, { title: 'Previously visible' })
    const signal = subscription.mock.calls.find(([name]) => name === 'access.changed')?.[1]
    expect(signal).toBeDefined()
    act(() =>
      signal?.(
        { workspace_id: '0' },
        {
          type: 'access.changed',
          data: { workspace_id: '0' },
          workspace_id: '0',
          seq: null,
          at: null,
        },
      ),
    )
    for (const key of keys) expect(client.getQueryData(key)).toBeUndefined()
  } finally {
    unmount()
    client.clear()
    subscription.mockRestore()
    vi.unstubAllGlobals()
  }
})
