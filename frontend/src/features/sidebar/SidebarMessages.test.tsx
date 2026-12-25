import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { SidebarMessages } from './SidebarMessages'

afterEach(() => vi.unstubAllGlobals())

it('retries the global sidebar list and gives favourite and unread items full-width links', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const makeRow = (id: string, name: string, unread: number, favourite: boolean) => ({
    conversation: { id, name, kind: 'channel', workspace_id: workspace.id },
    unread_count: unread,
    source_ids: [id],
    workspace_name: workspace.name,
    favourite,
  })
  let attempts = 0
  vi.stubGlobal('fetch', (request: Request) => {
    const url = new URL(request.url)
    expect(url.pathname).toBe('/api/v1/global-messages/conversations')
    expect(url.searchParams.get('sidebar')).toBe('true')
    attempts += 1
    return Promise.resolve(
      attempts === 1
        ? Response.json({}, { status: 500 })
        : Response.json({
            items: [makeRow('general', 'General', 0, true), makeRow('alerts', 'Alerts', 2, false)],
            next_cursor: null,
            unread_direct: 0,
            unread_channel: 1,
            unread_total: 4,
          }),
    )
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { unmount } = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/messages/general']}>
        <TooltipProvider>
          <SidebarMessages workspace={workspace} me="ada" scope="all" />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  try {
    const messages = within(screen.getByRole('navigation', { name: 'Messages' }))
    expect(await messages.findByRole('alert')).toHaveTextContent('Could not load conversations.')
    fireEvent.click(messages.getByRole('button', { name: 'Try again' }))
    const alert = await messages.findByRole('link', { name: /Alerts/ })
    expect(within(alert).getByText('2')).toBeVisible()
    expect(alert).toHaveAttribute('href', '/messages/alerts')
    // Channels keep their place, by name, whatever waits in them.
    const [all, unread, favourite] = messages.getAllByRole('link')
    expect(all).toHaveAttribute('href', '/messages')
    expect(within(all!).getByText('4')).toBeVisible()
    expect(favourite).toHaveAttribute('aria-current', 'page')
    expect(unread).toBe(alert)
    expect(attempts).toBe(2)

    // ⌥↑ opens the channel above; there is none further up.
    fireEvent.keyDown(window, { key: 'ArrowUp', altKey: true })
    expect(alert).toHaveAttribute('aria-current', 'page')
    fireEvent.keyDown(window, { key: 'ArrowDown', altKey: true, shiftKey: true })
    expect(alert).toHaveAttribute('aria-current', 'page')
    fireEvent.keyDown(window, { key: 'ArrowDown', altKey: true })
    expect(favourite).toHaveAttribute('aria-current', 'page')

    fireEvent.click(messages.getByRole('button', { name: 'Channels' }))
    expect(messages.getAllByRole('link')).toHaveLength(1)
    // What waits in a folded group still shows.
    expect(within(messages.getByRole('button', { name: /Channels/ })).getByText('2')).toBeVisible()
  } finally {
    unmount()
    client.clear()
  }
})

it('moves on from the open conversation beside the list of all messages', async () => {
  await i18n.changeLanguage('en')
  const workspace = { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company' } as Workspace
  const row = (id: string) => ({
    conversation: { id, name: id, kind: 'channel', workspace_id: workspace.id },
    unread_count: 0,
    source_ids: [id],
    workspace_name: workspace.name,
    favourite: true,
  })
  vi.stubGlobal('fetch', () =>
    Promise.resolve(
      Response.json({ items: ['a', 'b', 'c'].map(row), next_cursor: null, unread_total: 0 }),
    ),
  )
  const Address = () => {
    const { pathname, search } = useLocation()
    return <output>{pathname + search}</output>
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/messages/b?list=1']}>
        <TooltipProvider>
          <SidebarMessages workspace={workspace} me="bob" scope="all" />
          <Address />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByRole('link', { name: 'c' })
  fireEvent.keyDown(window, { key: 'ArrowDown', altKey: true })
  expect(screen.getByText('/messages/c?list=1')).toBeInTheDocument()
  client.clear()
})
