import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { HomeFeed } from './HomeFeed'

afterEach(() => vi.unstubAllGlobals())

it('keeps Home visible and refreshes starred DMs after a conversations failure', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], { user: { id: 'ada' }, workspaces: [workspace] })
  let fail = true
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/me/home'))
      return Response.json({ recent: [], assigned: [], reviews: [], mentions: [] })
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
      <MemoryRouter>
        <HomeFeed spaces={[workspace]} userId="ada" />
      </MemoryRouter>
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
