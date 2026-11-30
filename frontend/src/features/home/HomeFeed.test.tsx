import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { HomeFeed } from './HomeFeed'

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

function show(feed: object, workspace: Workspace) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/me/home')) return Response.json({ ...empty, ...feed })
    if (url.pathname.endsWith('/capture/inbox')) return Response.json([])
    if (url.searchParams.get('section') === 'navigation')
      return Response.json({ projects: [], favourites: [] })
    return Response.json({ conversations: [] })
  })
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter>
          <HomeFeed spaces={[workspace]} userId="ada" />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  )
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
  expect(brief.getByRole('link', { name: /Can you check the quote\?/ })).toHaveAttribute(
    'href',
    '/w/club/messages/grace',
  )
  expect(brief.getByText(/All workspaces/)).toBeVisible()
  client.clear()
})
