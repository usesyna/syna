import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { useSidebarContents } from './navigation'
import { SidebarMessages } from './SidebarMessages'

afterEach(() => vi.unstubAllGlobals())

it('shows a conversations failure beside working projects and retries only conversations', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const calls: (string | null)[] = []
  let fail = true
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/v1/auth/me')
      return Response.json({ user: { id: 'ada' }, workspaces: [workspace] })
    expect(url.pathname).toBe('/api/v1/me/sidebar/contents')
    const section = url.searchParams.get('section')
    calls.push(section)
    if (section === 'navigation')
      return Response.json({
        projects: [{ id: 'project', workspace_id: workspace.id, name: 'Operations' }],
        favourites: [],
      })
    if (fail) return Response.json({}, { status: 500 })
    return Response.json({
      conversations: [
        {
          id: 'alerts',
          name: 'Alerts',
          workspace_id: workspace.id,
          kind: 'channel',
          created_at: '2026-11-21',
          membership: { muted: false, unread_count: 2 },
        },
        {
          id: 'general',
          name: 'General',
          workspace_id: workspace.id,
          kind: 'channel',
          created_at: '2026-11-21',
          membership: { muted: true, unread_count: 5 },
        },
      ],
      participants: [],
    })
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  function Sidebar() {
    const contents = useSidebarContents([workspace], 'ada')
    return (
      <>
        {contents.projects.map((p) => (
          <div key={p.id}>{p.name}</div>
        ))}
        <SidebarMessages contents={contents} workspace={workspace} me="ada" scope="all" />
      </>
    )
  }
  const { unmount } = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/w/studio/c/general']}>
        <TooltipProvider>
          <Sidebar />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  try {
    const messages = within(screen.getByRole('navigation', { name: 'Messages' }))
    expect(await messages.findByRole('alert')).toHaveTextContent('Could not load conversations.')
    expect(screen.getByText('Operations')).toBeVisible()
    fail = false
    fireEvent.click(messages.getByRole('button', { name: 'Try again' }))
    const alerts = within(await messages.findByRole('link', { name: /Alerts/ }))
    expect(alerts.getByText('2')).toBeVisible()
    expect(messages.queryByRole('alert')).toBeNull()
    expect(
      within(messages.getByRole('link', { name: /All messages/ })).getByText('1'),
    ).toBeVisible()
    const general = within(messages.getByRole('link', { name: 'General' }))
    expect(general.queryByText('5')).toBeNull()
    expect(screen.getByText('Operations')).toBeVisible()
    expect(calls).toEqual(['navigation', 'conversations', 'conversations'])
  } finally {
    unmount()
    client.clear()
  }
})
