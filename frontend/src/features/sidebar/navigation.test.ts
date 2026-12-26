import { createElement, type PropsWithChildren } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import * as realtime from '@/api/RealtimeProvider'
import { describe, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import type { Conversation } from '@/features/conversations/api'
import i18n from '@/i18n'
import { createWorkspaces } from './CreateDestination'
import { sidebarThreads, useSidebarContents } from './navigation'

const space = (id: string, role: Workspace['role'] = 'editor') =>
  ({
    id,
    role,
    clearance_rank: 10,
    kind: 'company',
    role_needed: { create_projects: 'admin' },
  }) as unknown as Workspace
const now = Date.parse('2026-11-21T12:00:00Z')
const direct = (
  id: string,
  workspace_id: string,
  unread_count: number,
  muted = false,
  muted_until: string | null = null,
) =>
  ({
    id,
    workspace_id,
    kind: 'direct',
    participant_ids: ['me', 'peer'],
    created_at: id,
    membership: { unread_count, muted, muted_until },
  }) as Conversation

describe('sidebar scope', () => {
  const a = space('a', 'admin'),
    b = space('b'),
    guest = space('g', 'guest')
  it('combines readable direct conversations by person and excludes an inaccessible origin', () => {
    const sources = [direct('1', 'a', 2), direct('2', 'b', 3), direct('3', 'unknown', 100)]
    const entries = sidebarThreads([a, b, guest], sources, new Set(['1']), new Map(), 'me', now)
    expect(entries).toHaveLength(1)
    expect(entries[0]).toMatchObject({
      conversation: { id: '2' },
      favourite: true,
      unread: 5,
      common: [a, b],
    })
    expect(sidebarThreads([a, b, guest], sources, new Set(), new Map(), 'me', now, 'g')).toEqual([])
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
      now,
      'b',
    )
    expect(entries.map((e) => e.conversation.id)).toEqual(['1'])
    expect(entries[0]?.common).toEqual([a, b])
  })
  it('merges only unmuted unread messages and links to the DM with waiting messages', () => {
    const older = direct('1', 'a', 2, false, '2000-01-01T00:00:00Z')
    const muted = direct('2', 'b', 3, true)
    const snoozed = direct('3', 'b', 5, false, '2099-01-01T00:00:00Z')
    const [thread] = sidebarThreads(
      [a, b],
      [older, muted, snoozed],
      new Set(['2']),
      new Map(),
      'me',
      now,
    )
    expect(thread).toMatchObject({
      conversation: { id: '1' },
      favourite: true,
      ids: ['3', '2', '1'],
      unread: 2,
    })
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

it('restores waiting badges at each mute expiration without refetching the sidebar', async () => {
  vi.useFakeTimers()
  vi.setSystemTime(now)
  const client = new QueryClient()
  const spaces = [space('a'), space('b')]
  const key = ['sidebar', 'contents']
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  client.setQueryData([...key, 'navigation', 'me', undefined, undefined], {
    projects: [],
    favourites: [],
  })
  client.setQueryData([...key, 'conversations', 'me', undefined, undefined], {
    conversations: [
      direct('1', 'a', 2, false, new Date(now + 1_000).toISOString()),
      direct('2', 'b', 3, false, new Date(now + 2_000).toISOString()),
    ],
    participants: [],
  })
  const { result, unmount } = renderHook(() => useSidebarContents(spaces, 'me'), {
    wrapper: ({ children }: PropsWithChildren) =>
      createElement(QueryClientProvider, { client }, children),
  })
  try {
    expect(result.current.threads[0]?.unread).toBe(0)
    expect(result.current.waiting.size).toBe(0)
    await act(() => vi.advanceTimersByTimeAsync(1_000))
    expect(result.current.threads[0]?.unread).toBe(2)
    expect([...result.current.waiting]).toEqual(['a'])
    await act(() => vi.advanceTimersByTimeAsync(1_000))
    expect(result.current.threads[0]?.unread).toBe(5)
    expect([...result.current.waiting]).toEqual(['a', 'b'])
    expect(fetch).not.toHaveBeenCalled()
  } finally {
    unmount()
    client.clear()
    vi.unstubAllGlobals()
    vi.useRealTimers()
  }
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
      await act(async () => {
        await signal({}, { type, data: {}, workspace_id: '0', seq: null, at: null })
      })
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
      ['project-activity', 'handbook'],
      ['project-activity', 'handbook', 'pages', 0],
      ['synced-blocks', 'block', 'block'],
      ['synced-blocks', 'revisions', 'block'],
      ['synced-blocks', 'choices', '0', ''],
    ]
    const projects = ['workspaces', '0', 'projects']
    const contents = { workspace_id: '0', project_scope_changed: false }
    const accessChanged = subscription.mock.calls.find(([name]) => name === 'access.changed')![1]
    client.setQueryData(projects, [{ name: 'Still visible' }])
    for (const key of keys) client.setQueryData(key, { title: 'Previously visible' })
    act(() =>
      accessChanged(contents, {
        type: 'access.changed',
        data: contents,
        workspace_id: '0',
        seq: null,
        at: null,
      }),
    )
    for (const key of keys) expect(client.getQueryData(key)).toBeUndefined()
    expect(client.getQueryData(projects)).toEqual([{ name: 'Still visible' }])

    for (const [type, data, workspaceId] of [
      ['access.changed', { workspace_id: '0' }, '0'],
      ['membership.added', { user_id: 'me' }, '0'],
      ['membership.removed', { user_id: 'me' }, null],
    ] as const) {
      for (const key of keys) client.setQueryData(key, { title: 'Previously visible' })
      const signal = subscription.mock.calls.find(([name]) => name === type)![1]
      act(() => signal(data, { type, data, workspace_id: workspaceId, seq: null, at: null }))
      for (const key of keys) expect(client.getQueryData(key)).toBeUndefined()
      expect(client.getQueryData(projects)).toBeUndefined()
    }

    // Content that only changed (a page trashed, a message edited) stays shown while it
    // is read again, and documents kept for later are not dropped.
    const content = { workspace_id: '0', project_scope_changed: false, revoked: false }
    const kept = [...keys, projects, ['pages', 'page', 'idle'], ['sidebar', 'contents', 'x']]
    for (const key of kept) client.setQueryData(key, { title: 'Still visible' })
    act(() =>
      accessChanged(content, {
        type: 'access.changed',
        data: content,
        workspace_id: '0',
        seq: null,
        at: null,
      }),
    )
    for (const key of kept) {
      expect(client.getQueryData(key)).toEqual({ title: 'Still visible' })
      if (key !== projects) expect(client.getQueryState(key)?.isInvalidated).toBe(true)
    }

    const home = keys[0]!
    client.setQueryData(home, { title: 'Still visible' })
    const removed = subscription.mock.calls.find(([name]) => name === 'membership.removed')![1]
    const data = { user_id: 'someone-else' }
    act(() =>
      removed(data, { type: 'membership.removed', data, workspace_id: '0', seq: null, at: null }),
    )
    expect(client.getQueryData(home)).toEqual({ title: 'Still visible' })
  } finally {
    unmount()
    client.clear()
    subscription.mockRestore()
    vi.unstubAllGlobals()
  }
})

it.each([true, false])('checks access on hello (startup replay: %s)', async (resumed) => {
  await i18n.changeLanguage('en')
  class Socket {
    static instances: Socket[] = []
    onmessage?: (event: { data: string }) => void
    onclose?: (event: { code: number }) => void
    close() {}
    constructor(readonly url: string) {
      Socket.instances.push(this)
    }
    hello(resumed: boolean) {
      this.onmessage?.({
        data: JSON.stringify({
          type: 'hello',
          seq: 12,
          data: { user_id: 'me', resumed },
        }),
      })
    }
  }

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], {
    user: { id: 'me' },
    workspaces: [space('0')],
    realtimeCursor: 'startup',
  })
  const empty = { projects: [], favourites: [], conversations: [], participants: [] }
  vi.stubGlobal('WebSocket', Socket)
  vi.stubGlobal('fetch', async (request: Request) =>
    Response.json(
      new URL(request.url).pathname.endsWith('/auth/me')
        ? { user: { id: 'me' }, workspaces: [space('0')] }
        : empty,
    ),
  )
  const { unmount } = renderHook(() => useSidebarContents([space('0')], 'me'), {
    wrapper: ({ children }: PropsWithChildren) =>
      createElement(
        QueryClientProvider,
        { client },
        createElement(realtime.RealtimeProvider, { children }),
      ),
  })
  try {
    await waitFor(() => expect(Socket.instances).toHaveLength(1))
    const keys = [
      ['home', 'me'],
      ['inbox', 'me', 'feed'],
      ['tasks', 'me', 'rows'],
      ['sidebar', 'contents', 'navigation', 'me', 'revoked'],
    ]
    const activeRouteKeys = [
      ['workspaces', '0', 'projects'],
      ['workspaces', '0', 'settings'],
      ['messaging', 'list', '0'],
    ]
    for (const key of keys) client.setQueryData(key, { title: 'Previously visible' })
    for (const key of activeRouteKeys) client.setQueryData(key, { title: 'Just loaded' })
    expect(Socket.instances[0]?.url).toContain('?cursor=startup')
    act(() => Socket.instances[0]!.hello(resumed))
    for (const key of keys) {
      expect(client.getQueryData(key)).toEqual(
        resumed ? { title: 'Previously visible' } : undefined,
      )
      client.setQueryData(key, { title: 'Previously visible' })
    }
    for (const key of activeRouteKeys) {
      expect(client.getQueryData(key)).toEqual(resumed ? { title: 'Just loaded' } : undefined)
      client.setQueryData(key, { title: 'Just loaded' })
    }
    act(() => {
      Socket.instances[0]!.onclose?.({ code: 1006 })
      window.dispatchEvent(new Event('online'))
    })
    expect(Socket.instances[1]?.url).toContain('?cursor=12')
    act(() => Socket.instances[1]!.hello(true))
    for (const key of [...keys, ...activeRouteKeys])
      expect(client.getQueryData(key)).toBeUndefined()
  } finally {
    unmount()
    client.clear()
    vi.unstubAllGlobals()
  }
})

it('keeps navigation visible while an uncached conversation loads', async () => {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const spaces = [space('0')]
  const calls: URLSearchParams[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const params = new URL(request.url).searchParams
    calls.push(params)
    if (params.has('conversation_id')) return new Promise<Response>(() => {})
    return Response.json({
      projects: [{ id: 'project', workspace_id: '0', name: 'Operations' }],
      favourites: [
        { kind: 'project', target_id: 'project', workspace_id: '0', title: 'Operations' },
        {
          kind: 'conversation',
          conversation_kind: 'channel',
          target_id: 'unjoined',
          workspace_id: '0',
          title: 'Announcements',
        },
      ],
      conversations: [],
      participants: [],
    })
  })
  const { result, rerender, unmount } = renderHook(
    ({ current }: { current?: string }) => useSidebarContents(spaces, 'me', undefined, current),
    {
      initialProps: {},
      wrapper: ({ children }: PropsWithChildren) =>
        createElement(QueryClientProvider, { client }, children),
    },
  )
  try {
    await waitFor(() => expect(result.current.complete).toBe(true))
    expect(result.current.favourites.map(({ item }) => item.title)).toEqual([
      'Operations',
      'Announcements',
    ])
    expect(result.current.threads).toEqual([])
    rerender({ current: 'unjoined' })
    await waitFor(() => expect(calls.at(-1)?.get('conversation_id')).toBe('unjoined'))
    expect(result.current.pending).toBe(false)
    expect(result.current.projects.map((project) => project.name)).toEqual(['Operations'])
    expect(result.current.favourites.map(({ item }) => item.title)).toEqual([
      'Operations',
      'Announcements',
    ])
  } finally {
    unmount()
    client.clear()
    vi.unstubAllGlobals()
  }
})
