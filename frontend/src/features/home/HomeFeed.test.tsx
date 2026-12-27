import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import type { RealtimeFrame } from '@/api/realtime'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { localDay } from './feed'
import { HomeFeed } from './HomeFeed'
import { useHomeSync } from './sync'

type Handler = (data: unknown, frame: RealtimeFrame) => void
// The handlers of the components mounted now: an unmounted one no longer hears events.
const listeners = vi.hoisted(() => new Map<string, Set<{ current: Handler }>>())

vi.mock('@/api/RealtimeProvider', async (original) => {
  const react = await import('react')
  return {
    ...(await original<typeof import('@/api/RealtimeProvider')>()),
    useRealtime: (type: string, handler: Handler) => {
      const latest = react.useRef(handler)
      react.useLayoutEffect(() => {
        latest.current = handler
      })
      react.useEffect(() => {
        const set = listeners.get(type) ?? new Set()
        listeners.set(type, set)
        set.add(latest)
        return () => void set.delete(latest)
      }, [type])
    },
  }
})

function receive(type: string, data: unknown) {
  const frame = { type, seq: 'cursor', at: null, workspace_id: null, data } as RealtimeFrame
  act(() => {
    for (const handler of listeners.get(type) ?? []) handler.current(data, frame)
  })
}

/** The signed-in shell around Home, which keeps the Home caches in step with the stream. */
function Shell({ children }: { children?: ReactNode }) {
  useHomeSync('ada')
  return children
}

const empty = {
  recent: [],
  changes: [],
  assigned: [],
  reviews: [],
  mentions: [],
  replies: [],
  sources: [],
}

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

function renderHome(
  spaces: Workspace[],
  home: (url: URL) => Response | Promise<Response>,
  workspaceId?: string,
  other?: (url: URL, request: Request) => Response | undefined,
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: spaces })
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    const answer = other?.(url, request)
    if (answer) return answer
    if (url.pathname.endsWith('/me/home')) return home(url)
    if (url.pathname.endsWith('/capture/inbox')) return Response.json([])
    if (url.searchParams.get('section') === 'navigation')
      return Response.json({ projects: [], favourites: [] })
    return Response.json({ conversations: [] })
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <Shell>
            <HomeFeed spaces={spaces} workspaceId={workspaceId} userId="ada" />
          </Shell>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return client
}

function show(feed: object, workspace: Workspace) {
  return renderHome([workspace], () => Response.json({ ...empty, ...feed }))
}

it('lists the briefing by topic, keeps its rows out of the queue and hides it until tomorrow', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  // One instant for every mention, so the id alone decides which ones the briefing shows.
  const at = '2026-11-23T08:00:00Z'
  const mention = (id: string, excerpt: string) => ({
    id,
    workspace_id: workspace.id,
    kind: 'mention',
    source: { type: 'conversation', id: 'c' + id },
    place: '#launch',
    excerpt,
    path: '/messages/c?message=' + id,
    created_at: at,
  })
  show(
    {
      mentions: Array.from({ length: 6 }, (_, i) => mention('m' + i, 'Mention ' + i)),
      sources: [
        {
          id: 'jira',
          workspace_id: workspace.id,
          project_slug: 'general',
          project_name: 'General',
          name: 'Jira',
          state: 'error',
          last_success_at: null,
          updated_at: at,
        },
      ],
    },
    workspace,
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(brief.getByRole('region', { name: 'To review' })).toHaveTextContent('Jira isn’t syncing')
  const messages = within(brief.getByRole('region', { name: 'Messages' }))
  expect(messages.getAllByRole('listitem')).toHaveLength(4)
  const queue = within(screen.getByRole('region', { name: 'Do now' }))
  expect(queue.getByText('Mention 4')).toBeVisible()
  expect(queue.queryByText('Mention 1')).toBeNull()

  fireEvent.click(brief.getByRole('button', { name: 'Show more' }))
  expect(messages.getAllByRole('listitem')).toHaveLength(6)
  expect(queue.queryByText('Mention 4')).toBeNull()

  fireEvent.click(brief.getByRole('button', { name: 'Hide for today' }))
  expect(brief.getByText('Hidden for today')).toBeVisible()
  expect(brief.getByRole('button', { name: 'Restore' })).toHaveFocus()
  expect(queue.getByText('Mention 1')).toBeVisible()
  fireEvent.click(brief.getByRole('button', { name: 'Restore' }))
  expect(brief.getByText('Jira isn’t syncing')).toBeVisible()
})

it('keeps Home visible and refreshes starred DMs after a conversations failure', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  let fail = true
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/me/home')) return Response.json(empty)
    if (url.pathname.endsWith('/capture/inbox')) return Response.json([])
    if (url.pathname.endsWith('/notifications/settings')) return Response.json({})
    if (url.searchParams.get('section') === 'navigation')
      return Response.json({
        projects: [],
        favourites: [
          {
            kind: 'conversation',
            conversation_kind: 'direct',
            target_id: 'dm',
            workspace_id: workspace.id,
          },
        ],
      })
    if (fail) return Response.json({}, { status: 500 })
    return Response.json({
      conversations: [
        {
          id: 'dm',
          kind: 'direct',
          participant_ids: ['ada', 'grace'],
          participants: [{ user_id: 'grace', name: 'Grace' }],
        },
      ],
    })
  })
  const { unmount } = render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <HomeFeed spaces={[workspace]} userId="ada" />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  try {
    const favourites = within(await screen.findByRole('region', { name: 'Favourites' }))
    expect(await favourites.findByRole('alert')).toHaveTextContent('Could not load conversations.')
    expect(favourites.getByRole('button', { name: 'Try again' })).toBeEnabled()
    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    expect(await favourites.findByRole('link', { name: /Grace/ })).toBeVisible()
    expect(favourites.queryByRole('alert')).toBeNull()
  } finally {
    unmount()
    client.clear()
  }
})

it('keeps the briefing across every workspace when Home is filtered to one', async () => {
  await i18n.changeLanguage('en')
  const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const club = { id: 'club', slug: 'club', name: 'Club', kind: 'company' } as Workspace
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [studio, club] })
  const reply = {
    id: 'dm',
    workspace_id: club.id,
    kind: 'direct_message',
    source: { type: 'conversation', id: 'grace' },
    place: null,
    excerpt: 'Can you check the quote?',
    path: '/w/club/messages/grace',
    created_at: '2026-11-23T08:00:00Z',
  }
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/me/home'))
      return Response.json(
        url.searchParams.get('workspace_id') ? empty : { ...empty, replies: [reply] },
      )
    if (url.pathname.endsWith('/capture/inbox')) return Response.json([])
    if (url.searchParams.get('section') === 'navigation')
      return Response.json({ projects: [], favourites: [] })
    return Response.json({ conversations: [] })
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <HomeFeed spaces={[studio, club]} workspaceId={studio.id} userId="ada" />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(await brief.findByRole('link', { name: /Can you check the quote\?/ })).toHaveAttribute(
    'href',
    '/w/club/messages/grace',
  )
  expect(brief.getByText(/All workspaces/)).toBeVisible()
  client.clear()
})

it('drops a deleted direct message from the open briefing before Home reloads', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const reply = {
    id: 'n1',
    workspace_id: workspace.id,
    kind: 'direct_message',
    source: { type: 'conversation', id: 'grace' },
    target: { type: 'message', id: 'secret' },
    thread_id: null,
    place: null,
    excerpt: 'The salary offer',
    path: '/w/studio/messages/grace',
    created_at: '2026-11-23T08:00:00Z',
  }
  let reload = false
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/me/home'))
      return reload ? new Promise(() => {}) : Response.json({ ...empty, replies: [reply] })
    if (url.pathname.endsWith('/capture/inbox')) return Response.json([])
    if (url.searchParams.get('section') === 'navigation')
      return Response.json({ projects: [], favourites: [] })
    return Response.json({ conversations: [] })
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <Shell>
            <HomeFeed spaces={[workspace]} userId="ada" />
          </Shell>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('The salary offer')).toBeVisible()
  reload = true
  receive('message.deleted', {
    conversation_id: 'grace',
    message_id: 'other',
    thread_root_id: null,
  })
  expect(screen.getByText('The salary offer')).toBeVisible()
  receive('message.deleted', {
    conversation_id: 'grace',
    message_id: 'secret',
    thread_root_id: null,
  })
  // The reload never answers: only the cached feed can drop the message.
  await waitFor(() => expect(screen.queryByText('The salary offer')).toBeNull())
  client.clear()
})

it('drops a message deleted while Home was closed before Home shows again', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const reply = {
    id: 'n1',
    workspace_id: workspace.id,
    kind: 'direct_message',
    source: { type: 'conversation', id: 'grace' },
    target: { type: 'message', id: 'secret' },
    thread_id: null,
    place: null,
    excerpt: 'The salary offer',
    path: '/w/studio/messages/grace',
    created_at: '2026-11-23T08:00:00Z',
  }
  let reload = false
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/me/home'))
      return reload ? new Promise(() => {}) : Response.json({ ...empty, replies: [reply] })
    if (url.pathname.endsWith('/capture/inbox')) return Response.json([])
    if (url.searchParams.get('section') === 'navigation')
      return Response.json({ projects: [], favourites: [] })
    return Response.json({ conversations: [] })
  })
  const app = (home: boolean) => (
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <Shell>{home ? <HomeFeed spaces={[workspace]} userId="ada" /> : <p>Elsewhere</p>}</Shell>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>
  )
  const { rerender } = render(app(true))
  expect(await screen.findByText('The salary offer')).toBeVisible()
  rerender(app(false))
  reload = true
  receive('message.deleted', {
    conversation_id: 'grace',
    message_id: 'secret',
    thread_root_id: null,
  })
  await waitFor(() =>
    expect(JSON.stringify(client.getQueryData(['home', 'ada', 'all']))).not.toContain('secret'),
  )
  // Back within the freshness window, and the reload never answers: only the cache counts.
  rerender(app(true))
  expect(await screen.findByRole('region', { name: 'Morning briefing' })).toBeVisible()
  expect(screen.queryByText('The salary offer')).not.toBeInTheDocument()
  client.clear()
})

it('keeps a row both changed and assigned in each list, with the queue actions in the briefing', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const nextWeek = new Date()
  nextWeek.setDate(nextWeek.getDate() + 7)
  const page = {
    workspace_id: workspace.id,
    project_slug: 'general',
    project_name: 'General',
    updated_at: '2026-11-23T08:00:00Z',
  }
  const row = (id: string, title: string, due: string) => ({
    ...page,
    id,
    title,
    database_title: 'Tasks',
    due,
    version: 1,
    status_property: 'status',
    previous_status: 'todo',
    complete_status: 'done',
    schema_version: 1,
  })
  show(
    {
      changes: [{ ...page, id: 'plan', title: 'Launch plan' }],
      assigned: [
        row('plan', 'Launch plan', localDay(nextWeek)),
        row('quote', 'Send the quote', localDay(new Date())),
      ],
      reviews: [
        {
          id: 'fact',
          workspace_id: workspace.id,
          title: 'Budget is 40k',
          pending: true,
          raised_at: '2026-11-23T07:00:00Z',
        },
      ],
    },
    workspace,
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(brief.getByRole('region', { name: 'Changes' })).toHaveTextContent('Launch plan')
  expect(screen.getByText('Other assigned row (1)')).toBeInTheDocument()
  const due = within(brief.getByRole('region', { name: 'Due' }))
  expect(due.getByRole('button', { name: 'Done' })).toBeEnabled()
  const review = within(brief.getByRole('region', { name: 'To review' }))
  expect(review.getByRole('button', { name: 'Approve' })).toBeEnabled()
  fireEvent.click(due.getByRole('button', { name: 'Snooze' }))
  expect(brief.queryByRole('region', { name: 'Due' })).toBeNull()
  expect(screen.getByRole('button', { name: /Undo/ })).toBeVisible()
})

it('moves through the briefing with J/K and arrows without acting on the queue', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const at = (hour: number) => `2026-11-23T0${hour}:00:00Z`
  const page = (id: string, hour: number) => ({
    id,
    workspace_id: workspace.id,
    project_slug: 'general',
    project_name: 'General',
    title: 'Page ' + id,
    updated_at: at(hour),
  })
  const review = (id: string, hour: number) => ({
    id,
    workspace_id: workspace.id,
    title: 'Fact ' + id,
    pending: true,
    raised_at: at(hour),
  })
  const mention = (id: string, hour: number) => ({
    id,
    workspace_id: workspace.id,
    kind: 'mention',
    source: { type: 'conversation', id: 'c' + id },
    target: { type: 'message', id },
    place: '#launch',
    excerpt: 'Mention ' + id,
    path: '/messages/c?message=' + id,
    created_at: at(hour),
  })
  const feed = {
    ...empty,
    changes: [page('c1', 9), page('c2', 8), page('c3', 7)],
    reviews: [review('v1', 9), review('v2', 8), review('v3', 7)],
    mentions: [mention('m1', 6), mention('m2', 5), mention('m3', 4)],
  }
  const posts: string[] = []
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (request.method === 'POST') {
      posts.push(url.pathname)
      return Response.json({})
    }
    if (url.pathname.endsWith('/me/home')) return Response.json(feed)
    if (url.pathname.endsWith('/capture/inbox')) return Response.json([])
    if (url.searchParams.get('section') === 'navigation')
      return Response.json({ projects: [], favourites: [] })
    return Response.json({ conversations: [] })
  })
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <HomeFeed spaces={[workspace]} userId="ada" />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  const queue = within(screen.getByRole('region', { name: 'Do now' }))
  expect(queue.getByRole('button', { name: /Approve/ })).toBeVisible()
  const link = (name: string) => brief.getByRole('link', { name: new RegExp(name) })
  link('Page c1').focus()
  fireEvent.keyDown(document.activeElement!, { key: 'j' })
  expect(link('Page c2')).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' })
  expect(link('Fact v1')).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'k' })
  expect(link('Page c2')).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'a' })
  fireEvent.keyDown(document.activeElement!, { key: 's' })
  expect(posts).toEqual([])
  expect(queue.getByText('Fact v3')).toBeVisible()
  fireEvent.keyDown(window, { key: 'a' })
  await waitFor(() => expect(posts).toEqual(['/api/v1/memory/items/v3/review']))
  client.clear()
})

it('discards the first Home response when a message is deleted while it is loading', async () => {
  await i18n.changeLanguage('en')
  const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const reply = (id: string, excerpt: string) => ({
    id,
    workspace_id: studio.id,
    kind: 'direct_message',
    source: { type: 'conversation', id: 'grace' },
    target: { type: 'message', id },
    thread_id: null,
    place: null,
    excerpt,
    path: '/w/studio/messages/grace',
    created_at: '2026-11-23T08:00:00Z',
  })
  let resolveFirst!: (response: Response) => void
  const first = new Promise<Response>((resolve) => {
    resolveFirst = resolve
  })
  const fetchHome = vi
    .fn<() => Response | Promise<Response>>(() =>
      Response.json({ ...empty, replies: [reply('kept', 'Still here')] }),
    )
    .mockReturnValueOnce(first)
  const client = renderHome([studio], fetchHome)
  await waitFor(() => expect(fetchHome).toHaveBeenCalledTimes(1))
  receive('message.deleted', {
    conversation_id: 'grace',
    message_id: 'secret',
    thread_root_id: null,
  })
  resolveFirst(Response.json({ ...empty, replies: [reply('secret', 'The salary offer')] }))
  expect(await screen.findByText('Still here')).toBeVisible()
  expect(screen.queryByText('The salary offer')).not.toBeInTheDocument()
  client.clear()
})

it('shows an edit made while the first Home request was still loading', async () => {
  await i18n.changeLanguage('en')
  const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const reply = (excerpt: string) => ({
    id: 'n1',
    workspace_id: studio.id,
    kind: 'direct_message',
    source: { type: 'conversation', id: 'grace' },
    target: { type: 'message', id: 'quote' },
    thread_id: null,
    place: null,
    excerpt,
    path: '/w/studio/messages/grace',
    created_at: '2026-11-23T08:00:00Z',
  })
  let resolveFirst!: (response: Response) => void
  const first = new Promise<Response>((resolve) => {
    resolveFirst = resolve
  })
  const fetchHome = vi
    .fn<() => Response | Promise<Response>>(() =>
      Response.json({ ...empty, replies: [reply('The quote is 40k')] }),
    )
    .mockReturnValueOnce(first)
  const client = renderHome([studio], fetchHome)
  await waitFor(() => expect(fetchHome).toHaveBeenCalledTimes(1))
  receive('message.updated', { conversation_id: 'grace', message_id: 'quote' })
  resolveFirst(Response.json({ ...empty, replies: [reply('The quote is 30k')] }))
  expect(await screen.findByText('The quote is 40k')).toBeVisible()
  expect(screen.queryByText('The quote is 30k')).not.toBeInTheDocument()
  client.clear()
})

it('keeps scoped Home visible while the briefing loads, fails and retries', async () => {
  await i18n.changeLanguage('en')
  const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const club = { id: 'club', slug: 'club', name: 'Club', kind: 'company' } as Workspace
  const mention = {
    id: 'm1',
    workspace_id: studio.id,
    kind: 'mention',
    source: { type: 'conversation', id: 'launch' },
    target: { type: 'message', id: 'm1' },
    place: '#launch',
    excerpt: 'Ready to launch?',
    path: '/w/studio/messages/launch?message=m1',
    created_at: '2026-11-23T08:00:00Z',
  }
  const page = {
    id: 'plan',
    workspace_id: studio.id,
    project_slug: 'general',
    project_name: 'General',
    title: 'Launch plan',
    updated_at: mention.created_at,
  }
  let fail = true
  let finish!: () => void
  const pending = new Promise<void>((resolve) => {
    finish = resolve
  })
  const client = renderHome(
    [studio, club],
    async (url) => {
      if (url.searchParams.get('workspace_id') === studio.id)
        return Response.json({ ...empty, mentions: [mention], recent: [page] })
      await pending
      return fail
        ? Response.json({}, { status: 500 })
        : Response.json({ ...empty, mentions: [mention] })
    },
    studio.id,
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  const queue = within(screen.getByRole('region', { name: 'Do now' }))
  expect(brief.getByRole('status')).toHaveTextContent('Updating the briefing…')
  expect(brief.getByRole('button', { name: 'Refresh the briefing' })).toBeDisabled()
  expect(queue.getByText(mention.excerpt)).toBeVisible()
  finish()
  expect(await brief.findByText('Couldn’t load the briefing.')).toBeVisible()
  expect(queue.getByText(mention.excerpt)).toBeVisible()
  expect(screen.getByRole('region', { name: 'Recently updated' })).toHaveTextContent(page.title)
  expect(screen.getByRole('region', { name: 'Favourites' })).toBeVisible()
  fail = false
  fireEvent.click(brief.getByRole('button', { name: 'Try again' }))
  expect(await brief.findByText(mention.excerpt)).toBeVisible()
  expect(queue.queryByText(mention.excerpt)).not.toBeInTheDocument()
  client.clear()
})

it('offers a retry when a refresh of the briefing fails on filtered Home', async () => {
  await i18n.changeLanguage('en')
  const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const club = { id: 'club', slug: 'club', name: 'Club', kind: 'company' } as Workspace
  const page = {
    id: 'plan',
    workspace_id: club.id,
    project_slug: 'general',
    project_name: 'General',
    title: 'Launch plan',
    updated_at: '2026-11-23T08:00:00Z',
  }
  let fail = false
  const client = renderHome(
    [studio, club],
    (url) =>
      url.searchParams.get('workspace_id')
        ? Response.json(empty)
        : fail
          ? Response.json({}, { status: 500 })
          : Response.json({ ...empty, changes: [page] }),
    studio.id,
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(await brief.findByText('Launch plan')).toBeVisible()
  fail = true
  const refresh = brief.getByRole('button', { name: 'Refresh the briefing' })
  await waitFor(() => expect(refresh).toBeEnabled())
  fireEvent.click(refresh)
  expect(await brief.findByText('Couldn’t load the briefing.')).toBeVisible()
  expect(brief.queryByText('Launch plan')).not.toBeInTheDocument()
  fail = false
  fireEvent.click(brief.getByRole('button', { name: 'Try again' }))
  expect(await brief.findByText('Launch plan')).toBeVisible()
  client.clear()
})

it('asks for the new day’s feed when Home stays open past midnight', async () => {
  await i18n.changeLanguage('en')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'], shouldAdvanceTime: true })
  try {
    vi.setSystemTime(new Date(2026, 10, 23, 23, 59, 50))
    const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
    const home = vi.fn(() => Response.json(empty))
    const client = renderHome([studio], home)
    await screen.findByRole('region', { name: 'Morning briefing' })
    await waitFor(() => expect(home).toHaveBeenCalledTimes(1))
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    expect(home).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(10_000))
    await waitFor(() => expect(home).toHaveBeenCalledTimes(2))
    client.clear()
  } finally {
    vi.useRealTimers()
  }
})

it('drops a Home request still loading at midnight and keeps the new day’s feed', async () => {
  await i18n.changeLanguage('en')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'], shouldAdvanceTime: true })
  try {
    vi.setSystemTime(new Date(2026, 10, 23, 23, 59, 50))
    const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
    const reply = (excerpt: string) => ({
      id: 'n1',
      workspace_id: studio.id,
      kind: 'direct_message',
      source: { type: 'conversation', id: 'grace' },
      target: { type: 'message', id: 'quote' },
      thread_id: null,
      place: null,
      excerpt,
      path: '/w/studio/messages/grace',
      created_at: '2026-11-23T08:00:00Z',
    })
    let resolveFirst!: (response: Response) => void
    const first = new Promise<Response>((resolve) => {
      resolveFirst = resolve
    })
    const home = vi
      .fn<() => Response | Promise<Response>>(() =>
        Response.json({ ...empty, replies: [reply('Sent after midnight')] }),
      )
      .mockReturnValueOnce(first)
    const client = renderHome([studio], home)
    await waitFor(() => expect(home).toHaveBeenCalledTimes(1))
    await act(() => vi.advanceTimersByTimeAsync(15_000))
    await waitFor(() => expect(home).toHaveBeenCalledTimes(2))
    resolveFirst(Response.json({ ...empty, replies: [reply('Sent before midnight')] }))
    expect(await screen.findByText('Sent after midnight')).toBeVisible()
    expect(screen.queryByText('Sent before midnight')).not.toBeInTheDocument()
    client.clear()
  } finally {
    vi.useRealTimers()
  }
})

it('refreshes the shared Home feed once from the unfiltered briefing', async () => {
  await i18n.changeLanguage('en')
  const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const feed = {
    ...empty,
    reviews: [
      {
        id: 'budget',
        workspace_id: studio.id,
        title: 'Review the budget',
        pending: true,
        raised_at: '2026-11-23T08:00:00Z',
      },
    ],
  }
  let finish!: () => void
  const pending = new Promise<void>((resolve) => {
    finish = resolve
  })
  const home = vi
    .fn(async () => {
      await pending
      return Response.json(feed)
    })
    .mockResolvedValueOnce(Response.json(feed))
  const client = renderHome([studio], home)
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  const refresh = brief.getByRole('button', { name: 'Refresh the briefing' })
  await waitFor(() => expect(refresh).toBeEnabled())
  const before = home.mock.calls.length
  fireEvent.click(refresh)
  await waitFor(() => expect(refresh).toBeDisabled())
  finish()
  await waitFor(() => expect(refresh).toBeEnabled())
  expect(home).toHaveBeenCalledTimes(before + 1)
  client.clear()
})

it('writes the summary when first opened, citing only what the briefing lists', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const page = {
    workspace_id: workspace.id,
    project_id: 'general-id',
    project_slug: 'general',
    project_name: 'General',
    updated_at: '2026-11-23T08:00:00Z',
  }
  const written: string[] = []
  const memo = '3b2f0c4d-1e5a-4b6c-9d7e-8f9a0b1c2d3e'
  // Snoozed in the Inbox, and not in this Home feed: the server may still list it.
  const elsewhere = '9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b'
  const tomorrow = localDay(new Date(Date.now() + 864e5))
  localStorage.setItem(
    'syna.home.snooze.ada',
    JSON.stringify({ [memo]: tomorrow, [elsewhere]: tomorrow }),
  )
  renderHome(
    [workspace],
    () =>
      Response.json({
        ...empty,
        changes: [
          { ...page, id: 'plan', title: 'Launch plan' },
          { ...page, id: memo, title: 'Snoozed memo' },
        ],
      }),
    undefined,
    (url, request) => {
      if (!url.pathname.endsWith('/me/home/briefing/summary')) return undefined
      // What the person snoozed reaches no model and no sentence.
      expect(url.searchParams.getAll('snoozed')).toEqual([memo, elsewhere])
      if (request.method === 'GET') return Response.json({ state: 'available', sentences: [] })
      written.push(url.searchParams.get('language') ?? '')
      // Today and what is due are the server's to read, in the zone the person saved.
      expect(url.searchParams.has('time_zone')).toBe(false)
      expect(url.searchParams.has('day')).toBe(false)
      return Response.json({
        state: 'ready',
        sentences: [
          { text: 'The launch plan changed.', cites: [{ kind: 'page', id: 'plan' }] },
          { text: 'Something you no longer see.', cites: [{ kind: 'page', id: 'gone' }] },
        ],
      })
    },
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(brief.getByRole('link', { name: 'Briefing preferences' })).toHaveAttribute(
    'href',
    '/settings/you/notifications',
  )
  const summary = await brief.findByText('Summary')
  expect(written).toEqual([])
  fireEvent.click(summary)
  expect(await brief.findByText('The launch plan changed.')).toBeVisible()
  expect(written).toEqual(['en'])
  expect(brief.getByRole('link', { name: 'Open source 1: Launch plan' })).toHaveAttribute(
    'href',
    '/w/studio/p/general/pages/plan',
  )
  expect(brief.queryByText('Something you no longer see.')).toBeNull()
})

it('shows lists only without a model, and follows the briefing preferences', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const page = {
    workspace_id: workspace.id,
    project_slug: 'general',
    project_name: 'General',
    updated_at: '2026-11-23T08:00:00Z',
  }
  let settings = { briefing_enabled: true, briefing_hidden_projects: ['hidden-id'] }
  const feed = {
    ...empty,
    changes: [
      { ...page, project_id: 'general-id', id: 'plan', title: 'Launch plan' },
      { ...page, project_id: 'hidden-id', id: 'memo', title: 'Hidden memo' },
    ],
  }
  const client = renderHome(
    [workspace],
    () => Response.json(feed),
    undefined,
    (url) => {
      if (url.pathname.endsWith('/me/home/briefing/summary'))
        return Response.json({ state: 'no_model', sentences: [] })
      if (url.pathname.endsWith('/notifications/settings')) return Response.json(settings)
      return undefined
    },
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(await brief.findByText('Lists only. No model is set up.')).toBeVisible()
  expect(brief.queryByText('Summary')).toBeNull()
  expect(brief.getByText('Launch plan')).toBeVisible()
  expect(brief.queryByText('Hidden memo')).toBeNull()

  settings = { briefing_enabled: false, briefing_hidden_projects: [] }
  await act(() => client.invalidateQueries({ queryKey: ['notifications'] }))
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Morning briefing' })).toBeNull())
})

it('lists nothing in the briefing until the briefing preferences can be read', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const memo = {
    id: 'memo',
    title: 'Hidden memo',
    workspace_id: workspace.id,
    project_id: 'hidden-id',
    project_slug: 'hidden',
    project_name: 'Hidden',
    updated_at: '2026-11-23T08:00:00Z',
  }
  let readable = false
  renderHome(
    [workspace],
    () => Response.json({ ...empty, changes: [memo] }),
    undefined,
    (url) => {
      if (!url.pathname.endsWith('/notifications/settings')) return undefined
      if (!readable) return Response.json({ code: 'unavailable' }, { status: 503 })
      return Response.json({ briefing_enabled: true, briefing_hidden_projects: ['hidden-id'] })
    },
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(await brief.findByText('Couldn’t load the briefing.')).toBeVisible()
  expect(brief.queryByText('Hidden memo')).toBeNull()
  readable = true
  fireEvent.click(brief.getByRole('button', { name: 'Try again' }))
  expect(await brief.findByText('Nothing new for you today.')).toBeVisible()
  expect(brief.queryByText('Hidden memo')).toBeNull()
})

it('withholds the briefing with a retry when a refresh of its preferences fails', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const memo = {
    id: 'memo',
    title: 'Hidden memo',
    workspace_id: workspace.id,
    project_id: 'hidden-id',
    project_slug: 'hidden',
    project_name: 'Hidden',
    updated_at: '2026-11-23T08:00:00Z',
  }
  let settings = () => Response.json({ briefing_enabled: false, briefing_hidden_projects: [] })
  const client = renderHome(
    [workspace],
    () => Response.json({ ...empty, changes: [memo] }),
    undefined,
    (url) => {
      if (!url.pathname.endsWith('/notifications/settings')) return undefined
      return settings()
    },
  )
  await screen.findByRole('region', { name: 'Do now' })
  expect(screen.queryByRole('region', { name: 'Morning briefing' })).toBeNull()
  // The person turned it back on and hid the project elsewhere; this refresh fails.
  settings = () => Response.json({ code: 'unavailable' }, { status: 503 })
  await act(() => client.invalidateQueries({ queryKey: ['notifications'] }))
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(await brief.findByText('Couldn’t load the briefing.')).toBeVisible()
  expect(brief.queryByText('Hidden memo')).toBeNull()
  settings = () =>
    Response.json({ briefing_enabled: true, briefing_hidden_projects: ['hidden-id'] })
  fireEvent.click(brief.getByRole('button', { name: 'Try again' }))
  expect(await brief.findByText('Nothing new for you today.')).toBeVisible()
  expect(brief.queryByText('Hidden memo')).toBeNull()
})

it('offers to choose projects when the person left every one out of the briefing', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const memo = {
    id: 'memo',
    title: 'Hidden memo',
    workspace_id: workspace.id,
    project_id: 'general-id',
    project_slug: 'general',
    project_name: 'General',
    updated_at: '2026-11-23T08:00:00Z',
  }
  renderHome(
    [workspace],
    () => Response.json({ ...empty, changes: [memo] }),
    undefined,
    (url) => {
      if (url.pathname.endsWith('/notifications/settings'))
        return Response.json({ briefing_enabled: true, briefing_hidden_projects: ['general-id'] })
      if (url.searchParams.get('section') === 'navigation')
        return Response.json({ projects: [{ id: 'general-id', name: 'General' }], favourites: [] })
      return undefined
    },
  )
  const brief = within(await screen.findByRole('region', { name: 'Morning briefing' }))
  expect(await brief.findByText('Choose which projects to follow.')).toBeVisible()
  expect(brief.getByRole('link', { name: 'Choose projects' })).toHaveAttribute(
    'href',
    '/settings/you/notifications',
  )
  expect(brief.queryByText('Nothing new for you today.')).toBeNull()
  expect(brief.queryByRole('button', { name: 'Refresh' })).toBeNull()
})

it('asks for what is in view first, then for every workspace', async () => {
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const asked: (string | null)[] = []
  let answer: (response: Response) => void = () => {}
  renderHome(
    [workspace],
    (url) => {
      asked.push(url.searchParams.get('workspace_id'))
      return asked.length === 1
        ? new Promise<Response>((resolve) => (answer = resolve))
        : Response.json(empty)
    },
    'studio',
  )
  await waitFor(() => expect(asked).toEqual(['studio']))
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
  expect(asked).toEqual(['studio'])
  answer(Response.json(empty))
  await waitFor(() => expect(asked).toEqual(['studio', null]))
})

it('asks for one home when the briefing of every workspace is not shown', async () => {
  await i18n.changeLanguage('en')
  const studio = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const asked: (string | null)[] = []
  const home = (url: URL) => {
    asked.push(url.searchParams.get('workspace_id'))
    return Response.json(empty)
  }
  const settled = (enabled: boolean) => (url: URL) =>
    url.pathname.endsWith('/notifications/settings')
      ? Response.json({ briefing_enabled: enabled, briefing_hidden_projects: [] })
      : undefined
  // Turned off in the settings.
  const off = renderHome([studio], home, studio.id, settled(false))
  await screen.findByRole('heading', { name: 'Recently updated' })
  await waitFor(() => expect(off.isFetching()).toBe(0))
  expect(screen.queryByRole('region', { name: 'Morning briefing' })).toBeNull()
  expect(asked).toEqual([studio.id])
  cleanup()
  // Hidden until tomorrow: it is read once it is brought back.
  asked.length = 0
  localStorage.setItem('syna.home.snooze.ada', JSON.stringify({ briefing: '9999-12-31' }))
  const hidden = renderHome([studio], home, studio.id, settled(true))
  const show = await screen.findByRole('button', { name: 'Restore' })
  await waitFor(() => expect(hidden.isFetching()).toBe(0))
  expect(asked).toEqual([studio.id])
  fireEvent.click(show)
  await waitFor(() => expect(asked).toEqual([studio.id, null]))
})
