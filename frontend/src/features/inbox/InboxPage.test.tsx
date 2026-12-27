import { Profiler, useContext } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import * as realtime from '@/api/RealtimeProvider'
import { useSidebarContents } from '@/features/sidebar/navigation'
import { MemoryRouter, useNavigate } from 'react-router'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { sourceKeys } from '@/features/sources/api'
import { InboxContext, useInbox, useInboxCounts } from './api'
import { InboxProvider } from './InboxProvider'
import { entries } from './feed'
import type { Entry } from './feed'
import { InboxPage } from './InboxPage'

const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
const at = '2026-11-21T12:00:00Z'
const nextVersion = '2026-11-21T12:05:00Z'
const feed: Parameters<typeof entries>[0] = {
  revision: 'fixture',
  next_cursor: null,
  captures: [],
  publications: [],
  has_more: false,
  facts: [
    {
      id: 'fact',
      workspace_id: 'studio',
      title: 'Agreed date',
      level: 'Internal',
      project: 'Launch',
      created_at: at,
      updated_at: at,
    },
  ],
  tasks: [
    {
      id: 'task',
      workspace_id: 'studio',
      title: 'Confirm date',
      project_id: 'launch-id',
      project_name: 'Launch',
      project_slug: 'launch',
      database_title: 'Deadlines',
      due: '2026-11-21',
      version: 3,
      schema_version: 5,
      status_property: 'stage',
      previous_status: 'open',
      complete_status: 'closed',
      updated_at: at,
    },
  ],
  notices: [
    {
      id: 'notice',
      workspace_id: 'studio',
      kind: 'comment_reply',
      actor: 'Ada',
      actor_id: 'ada',
      source: { type: 'page', id: 'page' },
      target: { type: 'comment', id: 'comment' },
      thread_id: 'thread',
      place: 'Plan',
      count: null,
      mentions: 0,
      places: [],
      excerpt: 'Which date?',
      ending: null,
      path: '/w/studio',
      read_at: null,
      created_at: at,
    },
  ],
}
const items = entries(feed, [], [workspace])
const shell = {
  workspace,
  allWorkspaces: true,
  setTitle: () => {},
  topBarSlots: { actions: null, level: null, presence: null },
}

/** No contradiction to review: what the Inbox reads besides its feed. */
function noPairs(url: URL): Response {
  return Response.json(
    url.pathname.endsWith('/count') ? { count: 0 } : { items: [], next_cursor: null },
  )
}

/** Nothing to sort and no rule to accept. */
function noRouting(url: URL): Response {
  return Response.json(
    url.pathname.endsWith('/counts')
      ? { items: [], rules: [] }
      : { items: [], rules: [], next_cursor: null },
  )
}

async function show(
  queue: Entry[],
  loadFact?: () => Response | Promise<Response>,
  {
    tab = 'all',
    pairs = noPairs,
  }: { tab?: 'all' | 'people' | 'review'; pairs?: (url: URL) => Response } = {},
) {
  await i18n.changeLanguage('en')
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  })
  client.setQueryData(['me'], { user: { id: 'ada', name: 'Ada' }, workspaces: [workspace] })
  const detail = {
    body: '14 January',
    level_rank: 10,
    updated_at: at,
    review_status: 'pending',
    evidence: [
      { state: 'available', id: 'source', title: 'Agreement', excerpt: 'Confirmed for 14 January' },
    ],
  }
  const calls: { path: string; body: unknown }[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const path = new URL(request.url).pathname
    if (path.includes('/memory/contradictions')) return pairs(new URL(request.url))
    if (path.includes('/me/inbox/routing')) return noRouting(new URL(request.url))
    if (request.method === 'GET' && path.endsWith('/memory/items/fact'))
      return loadFact?.() ?? Response.json(detail)
    if (path.includes('/inbox/publications/')) {
      calls.push({ path, body: null })
      if (path.endsWith('/reject')) return new Response(null, { status: 204 })
      return Response.json(
        path.includes('/stale/')
          ? { state: 'failed', reason: 'rule_changed' }
          : { state: 'published', reason: null },
      )
    }
    calls.push({ path, body: await request.json() })
    if (path.endsWith('/review')) return new Response(null, { status: 204 })
    return Response.json({
      version: 4,
      comment: {},
      references: { users: [], items: [], pages: [] },
    })
  })
  const view = (items: Entry[]) => (
    <QueryClientProvider client={client}>
      <Toaster>
        <MemoryRouter>
          <ShellPageContext.Provider
            value={{
              workspace,
              allWorkspaces: true,
              setTitle: () => {},
              topBarSlots: { actions: null, level: null, presence: null },
            }}
          >
            <InboxContext.Provider
              value={{
                tab,
                setTab: () => {},
                items,
                counts: [
                  {
                    workspace_id: workspace.id,
                    count: 52,
                    review: 2,
                    approvals: 0,
                    people: 50,
                    captures: 0,
                    tasks: 0,
                    visible_tasks: 0,
                  },
                ],
                countsError: null,
                retryCounts: () => {},
                loadMore: undefined,
                hide: () => {},
                loading: false,
                error: null,
                retry: () => {},
              }}
            >
              <InboxPage />
            </InboxContext.Provider>
          </ShellPageContext.Provider>
        </MemoryRouter>
      </Toaster>
    </QueryClientProvider>
  )
  const { rerender } = render(view(queue))
  return { calls, updateQueue: (items: Entry[]) => rerender(view(items)) }
}
afterEach(() => vi.unstubAllGlobals())

it.each([
  ['a', 'approve'],
  ['x', 'reject'],
])('reviews the selected fact inline using %s', async (key, decision) => {
  const { calls } = await show(items.filter((i) => i.kind === 'review'))
  expect(await screen.findByText('Confirmed for 14 January')).toBeVisible()
  expect(screen.getByText(/Studio \/ Launch at the Internal level/)).toBeVisible()
  fireEvent.keyDown(document, { key })
  await waitFor(() =>
    expect(calls).toContainEqual({
      path: '/api/v1/me/inbox/facts/fact/review',
      body: { decision, expected_updated_at: at },
    }),
  )
})

const draft = (id: string, changes: Partial<Schemas['InboxPublication']> = {}): Entry =>
  entries(
    {
      ...feed,
      facts: [],
      tasks: [],
      notices: [],
      publications: [
        {
          id,
          workspace_id: 'studio',
          rule_id: 'rule',
          rule_name: 'Customer update',
          title: 'Friday update',
          target: 'channel',
          destination_id: 'customers-id',
          destination: 'customers',
          project_slug: null,
          approver_id: 'ada',
          approver: 'Ada',
          statements: [{ text: 'The launch moved to May.', source_ids: ['source'] }],
          withheld: false,
          created_at: at,
          expires_at: '2026-11-23T12:00:00Z',
          ...changes,
        },
      ],
    },
    [],
    [workspace],
  )[0]!

it.each([
  ['a', 'approve'],
  ['x', 'reject'],
])('decides the selected draft using %s', async (key, decision) => {
  const { calls } = await show([draft('draft')])
  expect(screen.getByText('Draft to approve')).toBeVisible()
  expect(screen.getByText('The launch moved to May.')).toBeVisible()
  expect(screen.getByText(/Prepared by the rule “Customer update”/)).toBeVisible()
  expect(screen.getAllByText('customers').length).toBeGreaterThan(0)
  fireEvent.keyDown(document, { key })
  await waitFor(() =>
    expect(calls).toContainEqual({
      path: `/api/v1/me/inbox/publications/draft/${decision}`,
      body: null,
    }),
  )
})

it('names nothing of a draft out of reach and only lets it be rejected', async () => {
  const { calls } = await show([
    draft('hidden', {
      rule_id: null,
      rule_name: null,
      title: null,
      destination_id: null,
      destination: null,
      statements: [],
      withheld: true,
    }),
  ])
  expect(screen.getAllByText('A draft you can no longer see').length).toBeGreaterThan(0)
  expect(screen.getByText(/Prepared by a rule you can no longer see/)).toBeVisible()
  expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull()
  fireEvent.keyDown(document, { key: 'a' })
  fireEvent.keyDown(document, { key: 'x' })
  await waitFor(() =>
    expect(calls).toContainEqual({
      path: '/api/v1/me/inbox/publications/hidden/reject',
      body: null,
    }),
  )
  expect(calls).not.toContainEqual({
    path: '/api/v1/me/inbox/publications/hidden/approve',
    body: null,
  })
})

it('says why an approved draft was not published', async () => {
  await show([draft('stale')])
  fireEvent.click(screen.getByRole('button', { name: /Approve/ }))
  expect(
    await screen.findByText('The rule changed or was paused after preparing it.'),
  ).toBeVisible()
})

it('refreshes the open fact on a feed version change and uses the newly displayed version', async () => {
  const [entry] = items.filter((item) => item.kind === 'review')
  let finish!: (response: Response) => void
  const refreshed = new Promise<Response>((resolve) => {
    finish = resolve
  })
  const load = vi
    .fn(() => refreshed)
    .mockResolvedValueOnce(
      Response.json({
        body: 'Friday works',
        evidence: [],
        level_rank: 10,
        review_status: 'pending',
        updated_at: at,
      }),
    )
  const { calls, updateQueue } = await show([entry!], load)
  expect(await screen.findByText('Friday works')).toBeVisible()

  updateQueue([{ ...entry!, fact: { ...entry!.fact, updated_at: nextVersion } }])
  await waitFor(() => expect(load).toHaveBeenCalledTimes(2))
  expect(screen.queryByText('Friday works')).not.toBeInTheDocument()
  const approve = screen.getByRole('button', { name: /Approve/ })
  expect(approve).toBeDisabled()
  fireEvent.keyDown(document, { key: 'a' })
  expect(calls).toEqual([])

  finish(
    Response.json({
      body: 'Monday works',
      evidence: [],
      level_rank: 10,
      review_status: 'pending',
      updated_at: nextVersion,
    }),
  )
  expect(await screen.findByText('Monday works')).toBeVisible()
  fireEvent.click(approve)
  await waitFor(() =>
    expect(calls).toEqual([
      {
        path: '/api/v1/me/inbox/facts/fact/review',
        body: { decision: 'approve', expected_updated_at: nextVersion },
      },
    ]),
  )
})

it('posts a reply to its original thread and ignores shortcuts while typing', async () => {
  const { calls } = await show(items)
  const field = screen.getByRole('textbox', { name: 'Reply' })
  fireEvent.keyDown(field, { key: 'j' })
  fireEvent.change(field, { target: { value: 'Friday works' } })
  fireEvent.click(screen.getByRole('button', { name: 'Reply' }))
  await waitFor(() =>
    expect(calls).toContainEqual({
      path: '/api/v1/comment-threads/thread/comments',
      body: { body: [{ type: 'text', text: 'Friday works', marks: [] }] },
    }),
  )
  expect(screen.getByText('Which date?')).toBeVisible()
  await waitFor(() => expect(field).toHaveValue(''))
})

it('restores each reply draft after the reconnect clears the Inbox feed', async () => {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const notice = feed.notices[0]!
  const notices = [notice, { ...notice, id: 'other', actor: 'Grace', excerpt: 'Which place?' }]
  const subscription = vi.spyOn(realtime, 'useRealtime').mockImplementation(() => {})
  const me = { user: { id: 'ada' }, workspaces: [workspace] }
  client.setQueryData(['me'], me)
  let deferred: Promise<Response> | undefined
  const response = () => Response.json({ ...feed, facts: [], tasks: [], notices })
  vi.stubGlobal('fetch', async (request: Request) => {
    const pathname = new URL(request.url).pathname
    if (pathname.includes('/memory/contradictions')) return noPairs(new URL(request.url))
    if (pathname.includes('/me/inbox/routing')) return noRouting(new URL(request.url))
    if (pathname.endsWith('/me/inbox')) return deferred ?? response()
    if (pathname.endsWith('/me/inbox/counts')) return Response.json([])
    if (pathname.endsWith('/auth/me')) return Response.json(me)
    return Response.json({ projects: [], favourites: [], conversations: [], participants: [] })
  })

  function Inbox() {
    useSidebarContents([workspace], 'ada')
    const inbox = useInbox(undefined)
    return (
      <ShellPageContext.Provider
        value={{
          workspace,
          allWorkspaces: true,
          setTitle: () => {},
          topBarSlots: { actions: null, level: null, presence: null },
        }}
      >
        <InboxContext.Provider value={inbox}>
          <InboxPage />
        </InboxContext.Provider>
      </ShellPageContext.Provider>
    )
  }

  const { unmount } = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/w/studio/inbox']}>
        <Inbox />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  try {
    const field = () => screen.getByRole('textbox', { name: 'Reply' })
    await screen.findByText('Which date?')
    fireEvent.change(field(), { target: { value: 'Draft for Ada' } })
    fireEvent.click(screen.getByRole('button', { name: /Grace/ }))
    expect(field()).toHaveValue('')
    fireEvent.change(field(), { target: { value: 'Draft for Grace' } })
    const hello = subscription.mock.calls.find(([name]) => name === 'hello')![1]
    const handshake = () =>
      hello({}, { type: 'hello', data: {}, workspace_id: null, seq: null, at: null })
    act(handshake)

    let release!: (value: Response) => void
    deferred = new Promise((resolve) => {
      release = resolve
    })
    act(handshake)
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Reply' })).toBeNull())
    await act(async () => release(response()))
    await screen.findByRole('button', { name: /Grace/ })
    fireEvent.click(screen.getByRole('button', { name: /Ada/ }))
    expect(field()).toHaveValue('Draft for Ada')
    fireEvent.click(screen.getByRole('button', { name: /Grace/ }))
    expect(field()).toHaveValue('Draft for Grace')
  } finally {
    unmount()
    subscription.mockRestore()
    client.clear()
  }
})

it('writes the completion status with the row version and undoes against the new version', async () => {
  const { calls } = await show(items.filter((i) => i.kind === 'task'))
  fireEvent.click(screen.getByRole('button', { name: /Mark done/ }))
  await waitFor(() =>
    expect(calls).toContainEqual({
      path: '/api/v1/database-rows/task',
      body: { base_version: 3, base_schema_version: 5, values: { stage: 'closed' } },
    }),
  )
  await waitFor(() => expect(screen.getByRole('button', { name: /Mark done/ })).toBeEnabled())
  fireEvent.keyDown(document, { key: 'z' })
  await waitFor(() =>
    expect(calls).toContainEqual({
      path: '/api/v1/database-rows/task',
      body: { base_version: 4, base_schema_version: 5, values: { stage: 'open' } },
    }),
  )
})

it('fetches badges alone in the shell and requests only the Solo feed when Inbox opens', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  const calls: URL[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    calls.push(url)
    return Response.json(
      url.pathname.endsWith('/counts')
        ? []
        : { facts: [], tasks: [], notices: [], captures: [], revision: 'fixture' },
    )
  })
  const { result, unmount } = renderHook(
    () => ({ inbox: useInbox(workspace.id), navigate: useNavigate() }),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/w/studio']}>{children}</MemoryRouter>
        </QueryClientProvider>
      ),
    },
  )
  await waitFor(() => expect(calls.map((c) => c.pathname)).toEqual(['/api/v1/me/inbox/counts']))
  await act(() => result.current.navigate('/w/studio/inbox/'))
  await waitFor(() => expect(calls).toHaveLength(2))
  expect(calls[1]?.searchParams.get('workspace_id')).toBe(workspace.id)
  expect(calls[1]?.searchParams.get('limit')).toBe('50')
  unmount()
  client.clear()
})

it('uses server filters and refreshes only counts and page one on notification events', async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  const subscription = vi.spyOn(realtime, 'useRealtime').mockImplementation(() => {})
  const calls: URL[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    calls.push(url)
    return Response.json(
      url.pathname.endsWith('/counts')
        ? []
        : {
            facts: [],
            notices: [],
            tasks: [],
            captures: [],
            revision: 'fixture',
            next_cursor: url.searchParams.get('cursor') === 'older' ? 'oldest' : 'older',
          },
    )
  })
  const { result, unmount } = renderHook(() => useInbox(workspace.id), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/w/studio/inbox']}>{children}</MemoryRouter>
      </QueryClientProvider>
    ),
  })
  try {
    act(() => {
      result.current.setTab('review')
      result.current.hide('hidden', 'dismissed')
    })
    await waitFor(() => expect(result.current.loadMore).toBeDefined())
    for (const cursor of ['older', 'oldest']) {
      act(() => result.current.loadMore!())
      await waitFor(() => expect(calls.at(-1)?.searchParams.get('cursor')).toBe(cursor))
      await waitFor(() => expect(result.current.loadMore).toBeDefined())
    }
    calls.length = 0
    const notify = [...subscription.mock.calls]
      .reverse()
      .find(([type]) => type === 'notification.created')![1]
    act(() =>
      notify(
        {},
        { type: 'notification.created', data: {}, workspace_id: workspace.id, seq: null, at: null },
      ),
    )
    await waitFor(() => expect(calls).toHaveLength(2))
    const feed = calls.find((c) => c.pathname.endsWith('/inbox'))!
    expect(Object.fromEntries(feed.searchParams)).toMatchObject({
      kind: 'review',
      hidden: 'hidden',
    })
    expect(feed.searchParams.has('cursor')).toBe(false)
  } finally {
    act(() => result.current.hide('hidden'))
    unmount()
    subscription.mockRestore()
    client.clear()
  }
})

it('drops a cached older excerpt when the first page reports a new revision', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  const notice = feed.notices[0]!
  let revised = false
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/counts')) return Response.json([])
    if (url.pathname.includes('/memory/contradictions')) return noPairs(url)
    const older = url.searchParams.has('cursor')
    return Response.json({
      ...feed,
      facts: [],
      tasks: [],
      notices: [
        older
          ? { ...notice, excerpt: revised ? 'The new excerpt' : 'The old excerpt' }
          : { ...notice, id: 'newer', excerpt: 'The first page' },
      ],
      next_cursor: older ? null : 'older',
      revision: revised ? 'changed' : 'initial',
    })
  })
  const { result, unmount } = renderHook(() => useInbox(undefined), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/w/studio/inbox']}>{children}</MemoryRouter>
      </QueryClientProvider>
    ),
  })
  const excerpts = () =>
    result.current.items.flatMap((item) => (item.kind === 'people' ? [item.notice.excerpt] : []))
  try {
    await waitFor(() => expect(result.current.loadMore).toBeDefined())
    act(() => result.current.loadMore!())
    await waitFor(() => expect(excerpts()).toContain('The old excerpt'))
    revised = true
    await act(async () => {
      await client.refetchQueries({ queryKey: ['inbox', 'ada', 'feed'], type: 'active' })
    })
    await waitFor(() => expect(excerpts()).toEqual(['The first page']))
    act(() => result.current.loadMore!())
    await waitFor(() => expect(excerpts()).toContain('The new excerpt'))
  } finally {
    unmount()
    client.clear()
  }
})

it('shows the server tab total when only one review is loaded', async () => {
  await show(items.filter((i) => i.kind === 'review'))
  await waitFor(() =>
    expect(screen.getByRole('button', { name: /To review/ })).toHaveTextContent('2'),
  )
  expect(screen.getByRole('button', { name: /Mentions and replies/ })).toHaveTextContent('50')
})

const pair = (id: string, first: string) => ({
  id,
  workspace_id: workspace.id,
  project_id: 'launch-id',
  relation: 'contradict',
  reason: null,
  status: 'open',
  level_rank: 10,
  facts: [first, 'The launch is on 21 January.'].map((body, index) => ({
    item: {
      id: `${id}-${index}`,
      project_id: 'launch-id',
      kind: 'fact',
      title: null,
      level_rank: 10,
      review_status: 'approved',
      review_revision: `r${index}`,
      created_at: at,
    },
    body,
    evidence: [],
  })),
  created_at: at,
  resolution: null,
  winner_id: null,
  effective_on: null,
  first_context: null,
  second_context: null,
  merged_id: null,
  decided_by_id: null,
  decided_at: null,
  can_resolve: true,
})

it('keeps the contradictions on one line of their own, out of every total', async () => {
  await show([], undefined, {
    pairs: (url) =>
      url.pathname.endsWith('/count')
        ? Response.json({ count: 7 })
        : Response.json({ items: [], next_cursor: null }),
  })
  const line = await screen.findByRole('button', { name: /^Contradictions to review/ })
  expect(line).toHaveTextContent('7')
  expect(line).toHaveAttribute('aria-expanded', 'false')
  expect(screen.getByRole('button', { name: /^To review/ })).toHaveTextContent('2')
  expect(screen.getByRole('button', { name: /^All/ })).toHaveTextContent('52')
})

it('loads more contradictions than the first page', async () => {
  await show([], undefined, {
    pairs: (url) =>
      url.pathname.endsWith('/count')
        ? Response.json({ count: 2 })
        : url.searchParams.get('cursor') === 'next'
          ? Response.json({
              items: [pair('late', 'The launch is on 28 January.')],
              next_cursor: null,
            })
          : Response.json({
              items: [pair('early', 'The launch is on 14 January.')],
              next_cursor: 'next',
            }),
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Contradictions to review/ }))
  expect(await screen.findByRole('button', { name: /The launch is on 14 January/ })).toBeVisible()
  expect(screen.queryByText(/The launch is on 28 January/)).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Show more' }))
  expect(await screen.findByRole('button', { name: /The launch is on 28 January/ })).toBeVisible()
})

it('says when the contradictions could not load instead of showing a caught-up Inbox', async () => {
  let failed = true
  await show([], undefined, {
    pairs: (url) =>
      url.pathname.endsWith('/count')
        ? Response.json({ count: 1 })
        : failed
          ? Response.json({}, { status: 503 })
          : Response.json({
              items: [pair('early', 'The launch is on 14 January.')],
              next_cursor: null,
            }),
  })
  fireEvent.click(await screen.findByRole('button', { name: /^Contradictions to review/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Contradictions to review couldn’t load.',
  )
  expect(screen.queryByText("You're up to date")).not.toBeInTheDocument()
  failed = false
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('button', { name: /The launch is on 14 January/ })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('refreshes the queue and shell badge for a capture saved in another session', async () => {
  vi.useFakeTimers()
  const connection = vi.spyOn(realtime, 'useRealtimeStatus').mockReturnValue('open')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const personal = { ...workspace, id: 'personal', kind: 'personal' }
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace, personal] })
  let captured = false
  vi.stubGlobal('fetch', async (request: Request) => {
    if (new URL(request.url).pathname.endsWith('/counts')) {
      return Response.json([{ workspace_id: personal.id, count: Number(captured) }])
    }
    return Response.json({
      revision: captured ? 'next' : 'fixture',
      captures: captured
        ? [{ id: 'clipping', title: 'New clipping', workspace_id: 'studio', created_at: at }]
        : [],
      tasks: [],
      notices: [],
      facts: [],
    })
  })
  const { result, unmount } = renderHook(
    () => ({ inbox: useInbox(undefined), badges: useInboxCounts() }),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/w/studio/inbox']}>{children}</MemoryRouter>
        </QueryClientProvider>
      ),
    },
  )
  try {
    await act(() => vi.advanceTimersByTimeAsync(100))
    expect(result.current.badges[0]?.count).toBe(0)
    expect(result.current.inbox.items).toEqual([])
    captured = true
    await act(() => vi.advanceTimersByTimeAsync(60_100))
    expect(result.current.badges[0]?.count).toBe(1)
    expect(result.current.inbox.items.map(({ id }) => id)).toEqual(['clipping'])
  } finally {
    unmount()
    client.clear()
    connection.mockRestore()
    vi.useRealTimers()
  }
})

it('keeps Inbox entries visible and retries a failed count without showing a zero total', async () => {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: 2, retryDelay: 0 } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  let failed = true
  let countRequests = 0
  vi.stubGlobal('fetch', async (request: Request) => {
    if (new URL(request.url).pathname.includes('/memory/contradictions')) {
      return noPairs(new URL(request.url))
    }
    if (new URL(request.url).pathname.includes('/me/inbox/routing')) {
      return noRouting(new URL(request.url))
    }
    if (new URL(request.url).pathname.endsWith('/counts')) {
      countRequests += 1
      if (failed) return Response.json({}, { status: 503 })
      return Response.json([
        { workspace_id: 'studio', count: 1, review: 0, people: 0, captures: 0, visible_tasks: 1 },
      ])
    }
    return Response.json({ ...feed, facts: [], notices: [] })
  })
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/w/studio/inbox']}>
        <ShellPageContext.Provider value={shell}>
          <InboxProvider workspaceId={undefined}>
            <InboxPage />
          </InboxProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  try {
    expect(await screen.findByRole('alert')).toHaveTextContent('Inbox counts couldn’t load.')
    expect(countRequests).toBe(3)
    expect(await screen.findByRole('button', { name: /Confirm date/ })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Inbox' })).toBeVisible()
    failed = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { name: 'Inbox 1' })).toBeVisible()
    expect(countRequests).toBe(4)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  } finally {
    view.unmount()
    client.clear()
  }
})

it('does not commit the shell when a refresh changes only the Inbox feed', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  let result = feed
  vi.stubGlobal('fetch', async (request: Request) =>
    Response.json(new URL(request.url).pathname.endsWith('/counts') ? [] : result),
  )
  const commits = vi.fn()
  function Feed() {
    const inbox = useContext(InboxContext)!
    const task = inbox.items.find((item) => item.kind === 'task')
    return <p>{task?.title}</p>
  }
  function Shell() {
    const counts = useInboxCounts()
    return (
      <>
        <Profiler id="sidebar" onRender={commits}>
          <aside>{counts.length}</aside>
        </Profiler>
        <InboxProvider workspaceId={workspace.id}>
          <Feed />
        </InboxProvider>
      </>
    )
  }
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/w/studio/inbox']}>
        <Shell />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  try {
    await screen.findByText('Confirm date')
    await waitFor(() => {
      expect(client.getQueriesData({ queryKey: ['inbox', 'ada', 'counts'] })[0]?.[1]).toEqual([])
    })
    commits.mockClear()
    result = { ...feed, tasks: [{ ...feed.tasks[0]!, title: 'Updated task' }] }
    await act(() => client.invalidateQueries({ queryKey: ['inbox', 'ada', 'feed'] }))
    await screen.findByText('Updated task')
    expect(commits).not.toHaveBeenCalled()
  } finally {
    view.unmount()
    client.clear()
  }
})

it('says when the contradictions could not be counted, and counts them again', async () => {
  let failed = true
  await show([], undefined, {
    pairs: (url) =>
      url.pathname.endsWith('/count')
        ? failed
          ? Response.json({}, { status: 503 })
          : Response.json({ count: 7 })
        : Response.json({ items: [], next_cursor: null }),
  })
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Contradictions to review couldn’t be counted.',
  )
  expect(screen.getByRole('button', { name: /^To review/ })).toHaveTextContent('2')
  expect(screen.getByRole('button', { name: /Mentions and replies/ })).toHaveTextContent('50')
  failed = false
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(
    await screen.findByRole('button', { name: /^Contradictions to review/ }),
  ).toHaveTextContent('7')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('drops what waits for a routing decision when access is revoked', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  const handlers = new Map<string, (data: unknown) => void>()
  const subscription = vi
    .spyOn(realtime, 'useRealtime')
    .mockImplementation((type, handler) => void handlers.set(type, handler as never))
  vi.stubGlobal('fetch', async () => Response.json([]))
  const routing = sourceKeys.inbox('ada')
  const counts = sourceKeys.inboxCounts('ada')
  const suggestions = sourceKeys.suggestions('github', 'ada')
  for (const key of [routing, counts, suggestions]) client.setQueryData(key, { cached: true })
  try {
    renderHook(() => useInbox(undefined), {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>
          <MemoryRouter>{children}</MemoryRouter>
        </QueryClientProvider>
      ),
    })

    act(() => handlers.get('access.changed')!({ revoked: true }))

    for (const key of [routing, counts, suggestions]) {
      expect(client.getQueryData(key)).toBeUndefined()
    }
  } finally {
    subscription.mockRestore()
    client.clear()
  }
})

it('says on "All" when the items to sort could not load, instead of "caught up"', async () => {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  let failed = true
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.includes('/memory/contradictions')) return noPairs(url)
    if (url.pathname.endsWith('/me/inbox/routing')) {
      return failed ? Response.json({}, { status: 503 }) : noRouting(url)
    }
    if (url.pathname.includes('/me/inbox/routing')) return noRouting(url)
    if (url.pathname.endsWith('/counts')) return Response.json([])
    return Response.json({ ...feed, facts: [], notices: [], tasks: [] })
  })
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/w/studio/inbox']}>
        <ShellPageContext.Provider value={shell}>
          <InboxProvider workspaceId={undefined}>
            <InboxPage />
          </InboxProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  try {
    expect(await screen.findByRole('alert')).toHaveTextContent('Items to sort couldn’t load.')
    expect(screen.queryByText("You're up to date")).toBeNull()
    failed = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
    expect(await screen.findAllByText("You're up to date")).not.toHaveLength(0)
  } finally {
    view.unmount()
    client.clear()
  }
})

it('keeps the items to sort it lists and no total when they could not be counted', async () => {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  const waiting = {
    id: 'w1',
    connection_id: 'github',
    connection_name: 'GitHub',
    connector: 'github',
    workspace_id: 'studio',
    rule_id: null,
    external_id: '1',
    type: 'issue',
    title: 'Rotate the keys',
    url: null,
    fields: {},
    min_level_rank: 0,
    restricted: false,
    private: false,
    suggestion: null,
    manageable: true,
    created_at: at,
    last_seen_at: at,
  }
  let failed = true
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.includes('/memory/contradictions')) return noPairs(url)
    if (url.pathname.endsWith('/me/inbox/routing/counts')) {
      return failed
        ? Response.json({}, { status: 503 })
        : Response.json({
            items: [{ workspace_id: 'studio', connection_id: 'github', count: 1 }],
            rules: [],
          })
    }
    if (url.pathname.endsWith('/me/inbox/routing')) {
      return Response.json({ items: [waiting], rules: [], next_cursor: null })
    }
    if (url.pathname.endsWith('/counts')) return Response.json([])
    return Response.json({ ...feed, facts: [], notices: [], tasks: [] })
  })
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/w/studio/inbox']}>
        <ShellPageContext.Provider value={shell}>
          <InboxProvider workspaceId={undefined}>
            <InboxPage />
          </InboxProvider>
        </ShellPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  try {
    expect(await screen.findByText('Items to sort couldn’t be counted.')).toBeVisible()
    expect(await screen.findAllByText('Rotate the keys')).not.toHaveLength(0)
    // Listed, so its tab stays; counted short, so no total is shown, on the group neither.
    expect(screen.getByRole('button', { name: 'To sort' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'All' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Items to sort' })).toBeVisible()
    failed = false
    fireEvent.click(screen.getAllByRole('button', { name: 'Try again' })[0]!)
    await waitFor(() => expect(screen.queryByText('Items to sort couldn’t be counted.')).toBeNull())
    expect(screen.getByRole('button', { name: 'To sort 1' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Items to sort 1' })).toBeVisible()
  } finally {
    view.unmount()
    client.clear()
  }
})
